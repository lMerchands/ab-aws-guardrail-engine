{{
    config(
        materialized='view'
    )
}}

WITH raw_exposures AS (
    SELECT
        CAST(exposure_id AS VARCHAR) AS exposure_id,
        CAST(experiment_id AS VARCHAR) AS experiment_id,
        CAST(user_id AS VARCHAR) AS user_id,
        CAST(variant AS VARCHAR) AS variant,
        CAST(expected_allocation AS DOUBLE) AS expected_allocation,
        CAST(exposed_at AS TIMESTAMP) AS exposed_at,
        CAST(country AS VARCHAR) AS country,
        CAST(device_type AS VARCHAR) AS device_type
    FROM read_parquet(
        's3://{{ var("s3_bucket") }}/raw/exposures/*/*.parquet',
        hive_partitioning = true
    )
),

deduplicated_exposures AS (
    SELECT
        experiment_id || '::' || user_id AS exposure_key,
        experiment_id,
        user_id,
        -- Attribute each user to their initial assignment (intent-to-treat)
        ARG_MIN(variant, exposed_at) AS variant,
        ARG_MIN(expected_allocation, exposed_at) AS expected_allocation,
        MIN(exposed_at) AS first_exposed_at,
        CAST(MIN(exposed_at) AS DATE) AS first_exposure_date,
        ARG_MIN(country, exposed_at) AS country,
        ARG_MIN(device_type, exposed_at) AS device_type,
        COUNT(*) AS exposure_count,
        COUNT(DISTINCT variant) AS distinct_variant_count,
        COUNT(DISTINCT variant) > 1 AS is_crossover
    FROM raw_exposures
    GROUP BY experiment_id, user_id
)

SELECT * FROM deduplicated_exposures
