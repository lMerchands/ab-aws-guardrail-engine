"""Statistical inference engine with SRM validation, Welch t-tests, and CUPED."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from scipy import stats


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = REPO_ROOT / "data" / "ab_experiments.duckdb"
SRM_ALPHA = 0.001
METRIC_ALPHA = 0.05


@dataclass(frozen=True)
class SrmResult:
    """Sample Ratio Mismatch diagnostic output."""

    n_control: int
    n_treatment: int
    expected_treatment_alloc: float
    chi2_stat: float
    p_value: float
    passed: bool


@dataclass(frozen=True)
class MetricInference:
    """Hypothesis test and confidence interval result for one metric."""

    name: str
    role: str
    control_mean: float
    treatment_mean: float
    abs_lift: float
    rel_lift_pct: float
    ci_low: float
    ci_high: float
    p_value: float
    stat_name: str
    stat_value: float
    extra_note: str = ""


def check_srm(df: pd.DataFrame, alpha: float = SRM_ALPHA) -> SrmResult:
    """Run Pearson Chi-square goodness-of-fit test against expected allocation."""
    n_control = int((df["variant"] == "control").sum())
    n_treatment = int((df["variant"] == "treatment").sum())
    total = n_control + n_treatment

    expected_alloc = float(df["expected_allocation"].iloc[0])
    expected_counts = np.array(
        [total * (1.0 - expected_alloc), total * expected_alloc], dtype=float
    )
    observed_counts = np.array([n_control, n_treatment], dtype=float)

    chi2_stat, p_value = stats.chisquare(f_obs=observed_counts, f_exp=expected_counts)
    return SrmResult(
        n_control=n_control,
        n_treatment=n_treatment,
        expected_treatment_alloc=expected_alloc,
        chi2_stat=float(chi2_stat),
        p_value=float(p_value),
        passed=bool(p_value >= alpha),
    )


def two_proportion_z_test(
    ctrl: np.ndarray, trt: np.ndarray, name: str, role: str
) -> MetricInference:
    """Run two-sided two-proportion Z-test with unpooled 95% CI."""
    n1, n2 = len(ctrl), len(trt)
    p1, p2 = float(np.mean(ctrl)), float(np.mean(trt))
    diff = p2 - p1

    pooled_p = (np.sum(ctrl) + np.sum(trt)) / (n1 + n2)
    pooled_se = float(np.sqrt(pooled_p * (1.0 - pooled_p) * (1.0 / n1 + 1.0 / n2)))
    z_stat = diff / pooled_se if pooled_se > 0 else 0.0
    p_value = float(2.0 * (1.0 - stats.norm.cdf(abs(z_stat))))

    unpooled_se = float(np.sqrt(p1 * (1.0 - p1) / n1 + p2 * (1.0 - p2) / n2))
    z_crit = float(stats.norm.ppf(1.0 - METRIC_ALPHA / 2.0))
    ci_low = diff - z_crit * unpooled_se
    ci_high = diff + z_crit * unpooled_se
    rel_lift_pct = (diff / p1 * 100.0) if p1 != 0 else 0.0

    return MetricInference(
        name=name,
        role=role,
        control_mean=p1,
        treatment_mean=p2,
        abs_lift=diff,
        rel_lift_pct=rel_lift_pct,
        ci_low=ci_low,
        ci_high=ci_high,
        p_value=p_value,
        stat_name="z",
        stat_value=float(z_stat),
    )


def welch_t_test(
    ctrl: np.ndarray,
    trt: np.ndarray,
    name: str,
    role: str,
    extra_note: str = "",
) -> MetricInference:
    """Run Welch's two-sample t-test with Welch-Satterthwaite 95% CI."""
    ctrl_clean = ctrl[~np.isnan(ctrl)]
    trt_clean = trt[~np.isnan(trt)]
    n1, n2 = len(ctrl_clean), len(trt_clean)

    m1, m2 = float(np.mean(ctrl_clean)), float(np.mean(trt_clean))
    v1, v2 = float(np.var(ctrl_clean, ddof=1)), float(np.var(trt_clean, ddof=1))
    diff = m2 - m1

    se2 = v1 / n1 + v2 / n2
    se = float(np.sqrt(se2))
    t_stat, p_value = stats.ttest_ind(trt_clean, ctrl_clean, equal_var=False)

    if se2 > 0:
        df_welch = (se2**2) / (((v1 / n1) ** 2) / (n1 - 1) + ((v2 / n2) ** 2) / (n2 - 1))
        t_crit = float(stats.t.ppf(1.0 - METRIC_ALPHA / 2.0, df=df_welch))
    else:
        t_crit = 1.96

    rel_lift_pct = (diff / m1 * 100.0) if m1 != 0 else 0.0
    return MetricInference(
        name=name,
        role=role,
        control_mean=m1,
        treatment_mean=m2,
        abs_lift=diff,
        rel_lift_pct=rel_lift_pct,
        ci_low=diff - t_crit * se,
        ci_high=diff + t_crit * se,
        p_value=float(p_value),
        stat_name="t",
        stat_value=float(t_stat),
        extra_note=extra_note,
    )


def cuped_revenue_test(df: pd.DataFrame) -> MetricInference:
    """Apply CUPED variance reduction on total_revenue using pre_exposure_revenue."""
    y = df["total_revenue"].to_numpy(dtype=float)
    x = df["pre_exposure_revenue"].to_numpy(dtype=float)
    is_trt = (df["variant"] == "treatment").to_numpy()

    var_x = float(np.var(x, ddof=1))
    if var_x > 0:
        cov_yx = float(np.cov(y, x, ddof=1)[0, 1])
        theta = cov_yx / var_x
        y_cuped = y - theta * (x - np.mean(x))
        raw_var = float(np.var(y, ddof=1))
        cuped_var = float(np.var(y_cuped, ddof=1))
        var_red_pct = (1.0 - cuped_var / raw_var) * 100.0 if raw_var > 0 else 0.0
        note = f"theta={theta:.3f}, variance_reduction={var_red_pct:.1f}%"
    else:
        y_cuped = y
        note = "variance_reduction=0.0%"

    return welch_t_test(
        y_cuped[~is_trt],
        y_cuped[is_trt],
        name="revenue_cuped_usd",
        role="Secondary (CUPED)",
        extra_note=note,
    )


def decide_verdict(srm: SrmResult, metrics: list[MetricInference]) -> tuple[str, str]:
    """Determine experiment launch recommendation from SRM and metric results."""
    if not srm.passed:
        return (
            "BLOCKED (SRM DETECTED)",
            f"Assignment skew failed Chi-square test (p={srm.p_value:.2e} < {SRM_ALPHA}). "
            "Do not trust treatment effect estimates.",
        )

    by_name = {m.name: m for m in metrics}
    latency = by_name["avg_latency_ms"]
    err_rate = by_name["error_rate"]
    conv = by_name["conversion_rate"]

    breaches: list[str] = []
    if latency.p_value < METRIC_ALPHA and latency.abs_lift > 0:
        breaches.append(
            f"avg_latency_ms +{latency.abs_lift:.1f}ms (p={latency.p_value:.2e})"
        )
    if err_rate.p_value < METRIC_ALPHA and err_rate.abs_lift > 0:
        breaches.append(
            f"error_rate +{err_rate.abs_lift * 100:.2f}pp (p={err_rate.p_value:.2e})"
        )

    if breaches:
        return (
            "HOLD / ROLLBACK (GUARDRAIL BREACH)",
            "Significant guardrail degradation: " + "; ".join(breaches),
        )

    if conv.p_value < METRIC_ALPHA and conv.abs_lift > 0:
        return (
            "SHIP (SIGNIFICANT WIN)",
            f"Primary conversion lifted +{conv.abs_lift * 100:.2f}pp "
            f"({conv.rel_lift_pct:+.1f}%, p={conv.p_value:.2e}) with healthy guardrails.",
        )

    return (
        "INCONCLUSIVE / ITERATE",
        "SRM and guardrails passed, but primary conversion lift is not statistically significant.",
    )


def analyze_experiment(exp_id: str, exp_df: pd.DataFrame) -> tuple[str, SrmResult, list[MetricInference]]:
    """Run full audit and inference pipeline for a single experiment."""
    total_exposed = len(exp_df)
    crossovers = int(exp_df["is_crossover"].sum())
    clean_df = exp_df.loc[~exp_df["is_crossover"]].copy()

    srm = check_srm(clean_df)

    ctrl_df = clean_df.loc[clean_df["variant"] == "control"]
    trt_df = clean_df.loc[clean_df["variant"] == "treatment"]

    metrics = [
        two_proportion_z_test(
            ctrl_df["converted"].to_numpy(dtype=float),
            trt_df["converted"].to_numpy(dtype=float),
            name="conversion_rate",
            role="Primary",
        ),
        welch_t_test(
            ctrl_df["total_revenue"].to_numpy(dtype=float),
            trt_df["total_revenue"].to_numpy(dtype=float),
            name="revenue_per_user_usd",
            role="Secondary",
        ),
        cuped_revenue_test(clean_df),
        welch_t_test(
            ctrl_df["avg_latency_ms"].to_numpy(dtype=float),
            trt_df["avg_latency_ms"].to_numpy(dtype=float),
            name="avg_latency_ms",
            role="Guardrail",
        ),
        two_proportion_z_test(
            ctrl_df["has_error"].to_numpy(dtype=float),
            trt_df["has_error"].to_numpy(dtype=float),
            name="error_rate",
            role="Guardrail",
        ),
    ]
    verdict, reason = decide_verdict(srm, metrics)

    print("=" * 88)
    print(f"EXPERIMENT : {exp_id}")
    print(
        f"UNITS      : {total_exposed:,} exposed | {crossovers} crossovers excluded "
        f"({crossovers / total_exposed * 100:.2f}%) | {len(clean_df):,} analyzed"
    )
    obs_pct = srm.n_treatment / (srm.n_control + srm.n_treatment) * 100.0
    exp_pct = srm.expected_treatment_alloc * 100.0
    srm_tag = "PASS" if srm.passed else "FAIL"
    print(
        f"SRM CHECK  : [{srm_tag}] control={srm.n_control:,} | treatment={srm.n_treatment:,} "
        f"(obs={obs_pct:.2f}% vs exp={exp_pct:.2f}%) | chi2={srm.chi2_stat:.3f}, p={srm.p_value:.3e}"
    )
    print("-" * 88)
    print(
        f"{'Metric':<22} {'Role':<18} {'Ctrl':>9} {'Trt':>9} "
        f"{'Lift':>10} {'95% CI':>19} {'p-value':>10}"
    )
    print("-" * 88)
    for m in metrics:
        ci_str = f"[{m.ci_low:+.3f}, {m.ci_high:+.3f}]"
        if m.name in ("conversion_rate", "error_rate"):
            ctrl_s = f"{m.control_mean * 100:.2f}%"
            trt_s = f"{m.treatment_mean * 100:.2f}%"
            lift_s = f"{m.abs_lift * 100:+.2f}pp"
            ci_str = f"[{m.ci_low * 100:+.2f}, {m.ci_high * 100:+.2f}]pp"
        else:
            ctrl_s = f"{m.control_mean:.2f}"
            trt_s = f"{m.treatment_mean:.2f}"
            lift_s = f"{m.abs_lift:+.2f}"
        print(
            f"{m.name:<22} {m.role:<18} {ctrl_s:>9} {trt_s:>9} "
            f"{lift_s:>10} {ci_str:>19} {m.p_value:>10.2e}"
        )
        if m.extra_note:
            print(f"  -> {m.extra_note}")
    print("-" * 88)
    print(f"DECISION   : {verdict}")
    print(f"RATIONALE  : {reason}")
    return verdict, srm, metrics


def main() -> int:
    db_path = Path(os.getenv("DUCKDB_PATH", str(DEFAULT_DB_PATH)))
    if not db_path.exists():
        raise FileNotFoundError(
            f"DuckDB database not found at {db_path}. Run `make transform` first."
        )

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        df = con.execute(
            "SELECT * FROM fct_user_experiment_metrics ORDER BY experiment_id, user_id"
        ).fetchdf()
    finally:
        con.close()

    if df.empty:
        raise RuntimeError("fct_user_experiment_metrics is empty.")

    summary: list[tuple[str, str, bool]] = []
    for exp_id, exp_df in df.groupby("experiment_id", sort=True):
        verdict, srm, _ = analyze_experiment(str(exp_id), exp_df)
        summary.append((str(exp_id), verdict, srm.passed))

    print("\n" + "=" * 88)
    print("PORTFOLIO SUMMARY")
    print("=" * 88)
    for exp_id, verdict, srm_ok in summary:
        print(f"- {exp_id:<20} | SRM={'PASS' if srm_ok else 'FAIL':<4} | {verdict}")
    print("=" * 88)
    return 0


if __name__ == "__main__":
    sys.exit(main())
