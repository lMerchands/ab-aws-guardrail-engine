{{
    config(
        materialized='view'
    )
}}

WITH raw_events AS (
    SELECT
        CAST(event_id AS VARCHAR) AS event_id,
        CAST(user_id AS VARCHAR) AS user_id,
        CAST(event_type AS VARCHAR) AS event_type,
        CAST(event_timestamp AS TIMESTAMP) AS event_timestamp,
        COALESCE(CAST(revenue_usd AS DOUBLE), 0.0) AS revenue_usd,
        CAST(latency_ms AS DOUBLE) AS latency_ms,
        CAST(is_error AS BOOLEAN) AS is_error,
        CAST(event_date AS DATE) AS event_date
    FROM read_parquet(
        's3://{{ var("s3_bucket") }}/raw/events/*/*.parquet',
        hive_partitioning = true
    )
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY event_id
        ORDER BY event_timestamp ASC
    ) = 1
)

SELECT * FROM raw_events
