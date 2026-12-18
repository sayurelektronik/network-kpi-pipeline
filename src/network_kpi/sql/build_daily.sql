INSERT INTO mart.region_kpi_daily
SELECT
    (h.hour_start AT TIME ZONE 'Asia/Jakarta')::date AS local_date,
    c.region,
    c.technology,
    count(DISTINCT h.hour_start),
    sum(h.traffic_gb),
    round(avg(h.prb_utilization_pct), 2),
    round(avg(h.dl_throughput_mbps), 2),
    -- Sum first, divide last: averaging hourly rates would over-weight quiet hours.
    round(100.0 * sum(h.call_drops) / NULLIF(sum(h.call_attempts), 0), 3),
    count(*) FILTER (WHERE h.prb_utilization_pct > 80)
FROM core.cell_kpi_hourly h
JOIN core.dim_cell c USING (cell_id)
-- Only hours that passed every check, now or after a repair.
JOIN ops.hour_status s ON s.hour_start = h.hour_start AND s.status <> 'Held back'
WHERE h.hour_start >= (%(first_day)s::date)::timestamp AT TIME ZONE 'Asia/Jakarta'
  AND h.hour_start < (%(last_day)s::date + 1)::timestamp AT TIME ZONE 'Asia/Jakarta'
GROUP BY 1, 2, 3;
