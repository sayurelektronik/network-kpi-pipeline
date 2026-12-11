-- Keep the newest version of each cell and hour. The WHERE clause on the upsert
-- stops a re-run of an old batch from overwriting a newer correction.
INSERT INTO core.cell_kpi_hourly AS target (
    hour_start, cell_id, emitted_at, prb_utilization_pct, active_users,
    dl_throughput_mbps, traffic_gb, call_attempts, call_drops
)
SELECT DISTINCT ON (hour_start, cell_id)
    hour_start, cell_id, emitted_at, prb_utilization_pct, active_users,
    dl_throughput_mbps, traffic_gb, call_attempts, call_drops
FROM raw.cell_kpi
WHERE batch_hour = %(batch_hour)s
ORDER BY hour_start, cell_id, emitted_at DESC
ON CONFLICT (hour_start, cell_id) DO UPDATE SET
    emitted_at          = EXCLUDED.emitted_at,
    prb_utilization_pct = EXCLUDED.prb_utilization_pct,
    active_users        = EXCLUDED.active_users,
    dl_throughput_mbps  = EXCLUDED.dl_throughput_mbps,
    traffic_gb          = EXCLUDED.traffic_gb,
    call_attempts       = EXCLUDED.call_attempts,
    call_drops          = EXCLUDED.call_drops
WHERE target.emitted_at < EXCLUDED.emitted_at;
