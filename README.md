# ab-aws-guardrail-engine

A local, end-to-end **A/B experimentation and guardrail engine** inspired by Minerva (Airbnb) and Confidence (Spotify). It simulates synthetic experiment traffic with realistic data quality hazards, lands Hive-partitioned Snappy Parquet directly into a local **AWS S3 emulator** (`aws-emulator` over HTTPS/SigV4), transforms and validates the semantic metric layer with **dbt-core + DuckDB (`httpfs`)**, and runs automated statistical inference (**SRM Chi-square check**, **two-proportion Z-test**, **Welch t-test**, and **CUPED** variance reduction) to emit ship/hold/block decisions.

![Architecture flow](assets/architecture-flow.gif)

---

## Key Highlights

- **4-layer local stack:** Synthetic ingestion (`Python` / `PyArrow` / `boto3`) → S3-compatible data lake (`Docker` + `aws-emulator` on `:9297` with TLS & SigV4) → semantic metric layer (`dbt-core` + `DuckDB`) → statistical inference (`SciPy`).
- **Intent-to-treat & causal hygiene:** Deduplicates exposure/event logs, flags crossover users (`COUNT(DISTINCT variant) > 1`), separates pre-exposure baseline covariates for CUPED, and enforces a 7-day causal attribution window (`attribution_window_days: 7`).
- **Zero-copy S3 reads:** dbt models read Parquet straight from S3 via DuckDB `httpfs` without intermediate downloads.
- **Automated decision guardrails:** Blocks inference on Sample Ratio Mismatch (`α = 0.001`) and flags statistically significant latency/error-rate regressions (`α = 0.05`) even when primary metrics appear positive.

---

## Portfolio Decision Summary

Deterministic run (`np.random.default_rng(42)`) across **3 experiments** and **22,000 exposed users** (**21,912 analyzed** after excluding 88 crossover users):

| Experiment | Analyzed (`Ctrl` / `Trt`) | SRM Check (`α = 0.001`) | Conversion Lift (95% CI) | CUPED Var. Reduction | Verdict |
|---|---:|---|---|---:|---|
| `exp_checkout_v2` | 9,960 (4,963 / 4,997) | PASS (`χ² = 0.116`, `p = 0.733`) | **+1.59 pp** (+12.25%, `p = 2.12e-02`) | **-8.67%** (`θ = 0.236`) | **SHIP (SIGNIFICANT WIN)** |
| `exp_recs_v3` | 5,976 (2,987 / 2,989) | PASS (`χ² = 0.001`, `p = 0.979`) | +1.06 pp (+8.99%, `p = 0.212`) | -10.44% (`θ = 0.218`) | **HOLD / ROLLBACK (GUARDRAIL BREACH)** |
| `exp_pricing_srm` | 5,976 (3,239 / 2,737) | **FAIL** (`χ² = 42.169`, `p = 8.37e-11`) | +1.33 pp (blocked) | -11.68% (`θ = 0.244`)* | **BLOCKED (SRM DETECTED)** |

*\*Informational only: treatment effect estimates are not trusted when SRM fails.*

---

## Detailed Experiment Results

### `exp_checkout_v2` — `SHIP (SIGNIFICANT WIN)`

Traffic split `50.17%` treatment vs. `50.00%` expected (`40` crossovers excluded, `0.40%`). Pre-exposure revenue balance check passed (`$24.46` vs. `$24.78`, Welch `p = 0.7372`). CUPED reduced revenue variance from `1,448.90` to `1,323.28` (`corr(Y, X) = 0.2945`, `-8.67%`), narrowing the 95% CI width from `$2.986` to `$2.854`.

| Metric | Role | Control | Treatment | Abs. Lift (Rel.) | 95% CI | Stat | p-value |
|---|---|---:|---:|---:|---:|---:|---:|
| `conversion_rate` | Primary | 13.00% (645) | 14.59% (729) | **+1.59 pp** (+12.25%) | `[+0.24, +2.95] pp` | `z = 2.3045` | `2.12e-02` |
| `revenue_per_user_usd` | Secondary | $11.43 | $14.50 | **+$3.07** (+26.84%) | `[+$1.58, +$4.56]` | `t = 4.0286` | `5.65e-05` |
| `revenue_cuped_usd` | Secondary (CUPED) | $11.47 | $14.46 | **+$2.99** (+26.09%) | `[+$1.57, +$4.42]` | `t = 4.1118` | `3.96e-05` |
| `avg_latency_ms` | Guardrail | 219.25 ms | 220.20 ms | +0.95 ms (+0.43%) | `[-0.44, +2.33] ms` | `t = 1.3350` | `1.82e-01` |
| `error_rate` | Guardrail | 0.83% (41) | 0.88% (44) | +0.05 pp (+6.59%) | `[-0.31, +0.42] pp` | `z = 0.2952` | `7.68e-01` |

### `exp_recs_v3` — `HOLD / ROLLBACK (GUARDRAIL BREACH)`

Traffic split `50.02%` treatment vs. `50.00%` expected (`24` crossovers excluded, `0.40%`). Pre-exposure balance passed (`$24.43` vs. `$25.69`, `p = 0.3074`). Both operational guardrails breached severely, triggering rollback.

| Metric | Role | Control | Treatment | Abs. Lift (Rel.) | 95% CI | Stat | p-value |
|---|---|---:|---:|---:|---:|---:|---:|
| `conversion_rate` | Primary | 11.82% (353) | 12.88% (385) | +1.06 pp (+8.99%) | `[-0.61, +2.73] pp` | `z = 1.2485` | `2.12e-01` |
| `revenue_per_user_usd` | Secondary | $9.90 | $11.25 | +$1.35 (+13.63%) | `[-$0.29, +$2.99]` | `t = 1.6130` | `1.07e-01` |
| `revenue_cuped_usd` | Secondary (CUPED) | $10.04 | $11.11 | +$1.07 (+10.70%) | `[-$0.48, +$2.63]` | `t = 1.3558` | `1.75e-01` |
| `avg_latency_ms` | Guardrail | 210.32 ms | 285.08 ms | **+74.75 ms** (+35.54%) | `[+72.93, +76.58] ms` | `t = 80.2408` | `< 1e-300`† |
| `error_rate` | Guardrail | 0.67% (20) | 2.81% (84) | **+2.14 pp** (+319.72%) | `[+1.48, +2.80] pp` | `z = 6.3276` | `2.49e-10` |

*†Printed as `0.00e+00` by IEEE 754 floating-point underflow at `t = 80.2408`.*

### `exp_pricing_srm` — `BLOCKED (SRM DETECTED)`

Simulated assignment bug (`actual_treatment_prob = 0.46` vs. `0.50` expected) produced an observed split of `45.80%` treatment (`2,737`) vs. `54.20%` control (`3,239`). Without the SRM gate, `revenue_per_user_usd` (`+$1.91`, `p = 0.0355`; CUPED `p = 0.0342`) and `avg_latency_ms` (`+1.86 ms`, `p = 0.0413`) would falsely look nominally significant on biased traffic.

| Metric *(untrusted — SRM failed)* | Role | Control | Treatment | Abs. Lift (Rel.) | 95% CI | Stat | p-value |
|---|---|---:|---:|---:|---:|---:|---:|
| `conversion_rate` | Primary | 10.84% (351) | 12.17% (333) | +1.33 pp (+12.27%) | `[-0.30, +2.96] pp` | `z = 1.6089` | `1.08e-01` |
| `revenue_per_user_usd` | Secondary | $9.82 | $11.73 | +$1.91 (+19.45%) | `[+$0.13, +$3.69]` | `t = 2.1032` | `3.55e-02` |
| `revenue_cuped_usd` | Secondary (CUPED) | $9.87 | $11.68 | +$1.81 (+18.34%) | `[+$0.14, +$3.48]` | `t = 2.1186` | `3.42e-02` |
| `avg_latency_ms` | Guardrail | 214.21 ms | 216.06 ms | +1.86 ms (+0.87%) | `[+0.07, +3.64] ms` | `t = 2.0414` | `4.13e-02` |
| `error_rate` | Guardrail | 0.90% (29) | 0.73% (20) | -0.16 pp (-18.39%) | `[-0.62, +0.29] pp` | `z = -0.7031` | `4.82e-01` |

---

## Simulated Volume & Data Quality

| Experiment | Users | Raw Exposures | Dup. Exp. | Crossovers | Raw Events | Dup. Events | Pre-exp. (CUPED) | In-window (7d) | Out-of-window (>7d) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `exp_checkout_v2` | 10,000 | 10,840 | 800 | 40 | 23,385 | 681 | 7,482 | 14,649 | 573 |
| `exp_recs_v3` | 6,000 | 6,504 | 480 | 24 | 13,938 | 405 | 4,545 | 8,617 | 371 |
| `exp_pricing_srm` | 6,000 | 6,504 | 480 | 24 | 13,866 | 403 | 4,484 | 8,613 | 366 |
| **Total** | **22,000** | **23,848** | **1,760** | **88** | **51,189** | **1,489** | **16,511** | **31,879** | **1,310** |

- **Storage:** `8` exposure partitions (`542.6 KB`) + `23` event partitions (`1,467.1 KB`) = **`1.96 MB`** Snappy Parquet total.
- **dbt materializations:** `stg_exposures` (22,000 rows), `stg_events` (49,700 deduplicated rows), `fct_user_experiment_metrics` (22,000 rows).
- **Data quality checks:** **`3/3` models OK, `28/28` dbt tests PASS** (`WARN=0`, `ERROR=0`). All `1,310` post-window events (8–11 days after exposure) were excluded by the 7-day attribution window.

---

## Execution Timings

Measured locally on **Python 3.12.5**, **dbt-core 1.12.7**, **dbt-duckdb 1.11.1**, and **DuckDB 2.0.1** reading local Hive-partitioned Snappy Parquet directly (excludes Docker/S3 TLS overhead from `aws-emulator`):

| Stage | Elapsed |
|---|---:|
| Synthetic simulation (3 experiments, 22,000 users) | `209.4 ms` |
| Hive-partitioned Snappy Parquet write (31 partitions) | `181.2 ms` |
| `dbt run` (CLI + SQL execution: `0.08s` + `0.08s` + `0.12s`) | `9.754 s` |
| `dbt test` (28 integrity tests) | `3.527 s` |
| `src/analyze_experiment.py` (SRM, Z-test, Welch, CUPED) | `2.052 s` |
| **Total end-to-end (local Parquet → DuckDB)** | **`15.734 s`** |

---

## Architecture & Repository Structure

```text
.
├── Makefile                        # One-command pipeline orchestration
├── docker-compose.yml              # Local aws-emulator (HTTPS :9297, SigV4)
├── requirements.txt
├── src/
│   ├── generate_logs.py            # Synthetic exposures/events -> S3 Hive Parquet
│   └── analyze_experiment.py       # SRM, two-proportion Z, Welch t, CUPED & verdicts
├── dbt_project/
│   ├── dbt_project.yml             # Attribution window var (7 days) & materializations
│   ├── profiles.yml                # DuckDB + httpfs S3 secret/CA configuration
│   └── models/
│       ├── staging/
│       │   ├── stg_exposures.sql   # Intent-to-treat assignment & crossover detection
│       │   ├── stg_events.sql      # Event deduplication by event_id
│       │   └── schema.yml          # Staging data quality tests
│       └── marts/
│           ├── fct_user_experiment_metrics.sql  # Semantic layer + CUPED covariates
│           └── schema.yml          # Mart data quality tests
└── assets/
    ├── architecture-flow.gif       # Animated 4-layer architecture overview
    └── architecture-diagram.png    # Static architecture snapshot
```

---

## Quickstart

**Prerequisites:** Docker, Python 3.12+ (`uv` optional; falls back to `venv` + `pip`).

Run the full pipeline (environment setup → local AWS S3 emulator → synthetic ingestion → `dbt run` & `dbt test` → statistical analysis):

```bash
make pipeline
```

Individual stages:

```bash
make setup       # Create .venv and install requirements.txt
make up          # Start aws-emulator container on https://127.0.0.1:9297
make ingest      # Simulate logs and write Hive-partitioned Parquet to S3
make transform   # Run dbt models and 28 data quality tests via DuckDB httpfs
make analyze     # Execute SRM, hypothesis tests, CUPED, and launch verdicts
make down        # Stop aws-emulator container
make clean       # Stop container and remove .venv, data/, .aws-emulator/, dbt artifacts
```

---

## Notes & Scope

- Data is **100% synthetic** (`np.random.default_rng(42)`) and designed to exercise three canonical experimentation outcomes (clean win, guardrail breach, and SRM-blocked run).
- All cloud storage operations target the local `aws-emulator` container over TLS with SigV4 signing; no AWS account or external billing is required.
