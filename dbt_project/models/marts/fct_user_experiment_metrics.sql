{{
    config(
        materialized='table'
    )
}}

WITH exposures AS (
    SELECT * FROM {{ ref('stg_exposures') }}
),

events AS (
    SELECT * FROM {{ ref('stg_events') }}
),

joined AS (
    SELECT
        ex.exposure_key,
        ex.experiment_id,
        ex.user_id,
        ex.variant,
        ex.expected_allocation,
        ex.first_exposed_at,
        ex.first_exposure_date,
        ex.country,
        ex.device_type,
        ex.exposure_count,
        ex.is_crossover,
        e.event_id,
        e.event_type,
        e.event_timestamp,
        e.revenue_usd,
        e.latency_ms,
        e.is_error,
        e.event_timestamp < ex.first_exposed_at AS is_pre_exposure,
        (
            e.event_timestamp >= ex.first_exposed_at
            AND e.event_timestamp <= ex.first_exposed_at + INTERVAL '{{ var("attribution_window_days", 7) }} days'
        ) AS is_in_attribution_window
    FROM exposures AS ex
    LEFT JOIN events AS e
        ON ex.user_id = e.user_id
)

SELECT
    exposure_key,
    experiment_id,
    user_id,
    variant,
    expected_allocation,
    first_exposed_at,
    first_exposure_date,
    country,
    device_type,
    exposure_count,
    is_crossover,

    -- Pre-exposure baseline covariates (for CUPED variance reduction)
    COALESCE(SUM(CASE WHEN is_pre_exposure THEN 1 ELSE 0 END), 0) AS pre_exposure_events,
    COALESCE(SUM(CASE WHEN is_pre_exposure THEN revenue_usd ELSE 0.0 END), 0.0) AS pre_exposure_revenue,

    -- Causal post-exposure metrics within the configured attribution window
    COALESCE(MAX(CASE WHEN is_in_attribution_window AND event_type = 'purchase' THEN 1 ELSE 0 END), 0) AS converted,
    COALESCE(SUM(CASE WHEN is_in_attribution_window AND event_type = 'purchase' THEN 1 ELSE 0 END), 0) AS purchase_count,
    COALESCE(SUM(CASE WHEN is_in_attribution_window THEN revenue_usd ELSE 0.0 END), 0.0) AS total_revenue,
    AVG(CASE WHEN is_in_attribution_window THEN latency_ms END) AS avg_latency_ms,
    COALESCE(SUM(CASE WHEN is_in_attribution_window AND is_error THEN 1 ELSE 0 END), 0) AS error_events,
    COALESCE(MAX(CASE WHEN is_in_attribution_window AND is_error THEN 1 ELSE 0 END), 0) AS has_error,
    COALESCE(SUM(CASE WHEN is_in_attribution_window THEN 1 ELSE 0 END), 0) AS post_exposure_events
FROM joined
GROUP BY
    exposure_key,
    experiment_id,
    user_id,
    variant,
    expected_allocation,
    first_exposed_at,
    first_exposure_date,
    country,
    device_type,
    exposure_count,
    is_crossover
