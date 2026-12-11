-- Rebuild every local day this batch touched. Corrections reach back two hours,
-- so a batch just after midnight can change yesterday as well.
INSERT INTO mart.region_kpi_daily
SELECT
    (h.hour_start AT TIME ZONE 'Asia/Jakarta')::date AS local_date,
    c.region,
    c.technology,
    sum(h.traffic_gb),
    round(avg(h.prb_utilization_pct), 2),
    round(avg(h.dl_throughput_mbps), 2),
    -- Sum first, divide last: averaging hourly rates would over-weight quiet hours.
    round(100.0 * sum(h.call_drops) / NULLIF(sum(h.call_attempts), 0), 3),
    count(*) FILTER (WHERE h.prb_utilization_pct > 80)
FROM core.cell_kpi_hourly h
JOIN core.dim_cell c USING (cell_id)
WHERE h.hour_start >= (%(first_day)s::date)::timestamp AT TIME ZONE 'Asia/Jakarta'
  AND h.hour_start < (%(last_day)s::date + 1)::timestamp AT TIME ZONE 'Asia/Jakarta'
  -- Only hours that passed every check. Unchecked hours count as not passed:
  -- the first backfilled batch brings corrections for hours that were never loaded.
  AND (SELECT bool_and(q.passed) FROM ops.quality_result q WHERE q.hour_start = h.hour_start)
GROUP BY 1, 2, 3
ON CONFLICT (local_date, region, technology) DO UPDATE SET
    traffic_gb          = EXCLUDED.traffic_gb,
    avg_prb_pct         = EXCLUDED.avg_prb_pct,
    avg_throughput_mbps = EXCLUDED.avg_throughput_mbps,
    call_drop_rate_pct  = EXCLUDED.call_drop_rate_pct,
    busy_cell_hours     = EXCLUDED.busy_cell_hours;
