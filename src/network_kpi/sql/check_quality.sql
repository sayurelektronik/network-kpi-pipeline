-- Check the batch hour, plus any older hour that received late rows.
WITH touched AS (
    SELECT %(batch_hour)s::timestamptz AS hour_start
    UNION
    -- Skip hours that were never loaded: the first batch ever brings corrections for those.
    SELECT r.hour_start
    FROM raw.cell_kpi r
    WHERE r.batch_hour = %(batch_hour)s
      AND EXISTS (SELECT 1 FROM ops.quality_result q WHERE q.hour_start = r.hour_start)
),
stats AS (
    SELECT
        t.hour_start,
        (SELECT count(*) FROM core.dim_cell) AS expected,
        count(h.cell_id) AS actual,
        count(h.cell_id) FILTER (WHERE h.prb_utilization_pct IS NULL) AS nulls,
        count(h.cell_id) FILTER (WHERE h.prb_utilization_pct NOT BETWEEN 0 AND 100
                                    OR h.dl_throughput_mbps < 0
                                    OR h.traffic_gb < 0
                                    OR h.call_drops > h.call_attempts) AS invalid
    FROM touched t
    LEFT JOIN core.cell_kpi_hourly h USING (hour_start)
    GROUP BY t.hour_start
)
INSERT INTO ops.quality_result AS old
    (hour_start, check_name, passed, problem, first_failed_batch)
SELECT
    s.hour_start,
    c.check_name,
    c.passed,
    CASE WHEN NOT c.passed THEN c.problem END,
    CASE WHEN NOT c.passed THEN %(batch_hour)s::timestamptz END
FROM stats s
CROSS JOIN LATERAL (VALUES
    ('Completeness', s.actual >= s.expected * 0.95,
        s.actual || ' of ' || s.expected || ' cells arrived'),
    -- PRB can be missing now and then; more than 10 percent suggests a broken feed.
    ('Missing values', s.nulls <= s.actual * 0.10,
        s.nulls || ' of ' || s.actual || ' cells have no PRB value'),
    ('Valid range', s.invalid = 0,
        s.invalid || ' cells report impossible values')
) AS c (check_name, passed, problem)
ON CONFLICT (hour_start, check_name) DO UPDATE SET
    passed             = EXCLUDED.passed,
    -- Keep the original problem after a repair, so the history stays visible.
    problem            = COALESCE(EXCLUDED.problem, old.problem),
    first_failed_batch = COALESCE(old.first_failed_batch, EXCLUDED.first_failed_batch),
    repaired_batch     = CASE
        WHEN EXCLUDED.passed AND old.first_failed_batch IS NOT NULL
        THEN COALESCE(old.repaired_batch, %(batch_hour)s::timestamptz)
    END;
