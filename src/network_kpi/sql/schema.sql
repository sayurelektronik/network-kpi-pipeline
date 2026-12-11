CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS mart;
CREATE SCHEMA IF NOT EXISTS ops;

-- Exactly what the source sent, duplicates and corrections included.
CREATE TABLE IF NOT EXISTS raw.cell_kpi (
    batch_hour          timestamptz NOT NULL,
    cell_id             text        NOT NULL,
    hour_start          timestamptz NOT NULL,
    emitted_at          timestamptz NOT NULL,
    prb_utilization_pct numeric(5, 2),
    active_users        integer,
    dl_throughput_mbps  numeric(8, 2),
    traffic_gb          numeric(10, 2),
    call_attempts       integer,
    call_drops          integer
);
CREATE INDEX IF NOT EXISTS cell_kpi_batch_idx ON raw.cell_kpi (batch_hour);

CREATE TABLE IF NOT EXISTS core.dim_cell (
    cell_id    text PRIMARY KEY,
    site_id    text NOT NULL,
    region     text NOT NULL,
    technology text NOT NULL
);

-- One row per cell and hour, always the latest version.
CREATE TABLE IF NOT EXISTS core.cell_kpi_hourly (
    hour_start          timestamptz NOT NULL,
    cell_id             text        NOT NULL REFERENCES core.dim_cell,
    emitted_at          timestamptz NOT NULL,
    prb_utilization_pct numeric(5, 2),
    active_users        integer,
    dl_throughput_mbps  numeric(8, 2),
    traffic_gb          numeric(10, 2),
    call_attempts       integer,
    call_drops          integer,
    PRIMARY KEY (hour_start, cell_id)
);

CREATE TABLE IF NOT EXISTS mart.region_kpi_daily (
    local_date          date    NOT NULL,
    region              text    NOT NULL,
    technology          text    NOT NULL,
    traffic_gb          numeric NOT NULL,
    avg_prb_pct         numeric,
    avg_throughput_mbps numeric,
    call_drop_rate_pct  numeric,
    busy_cell_hours     integer NOT NULL,
    PRIMARY KEY (local_date, region, technology)
);

CREATE TABLE IF NOT EXISTS ops.quality_result (
    hour_start timestamptz NOT NULL,
    check_name text        NOT NULL,
    passed     boolean     NOT NULL,
    detail     text        NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (hour_start, check_name)
);
