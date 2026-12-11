"""Integration tests. They need an empty database in NETWORK_KPI_TEST_DSN."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import psycopg.conninfo
import pytest

from network_kpi import generate, pipeline

HOUR = datetime(2026, 1, 15, 13, tzinfo=UTC)
DSN = os.getenv("NETWORK_KPI_TEST_DSN")

pytestmark = pytest.mark.skipif(not DSN, reason="NETWORK_KPI_TEST_DSN is not set")


@pytest.fixture(autouse=True)
def database(monkeypatch):
    # These tests truncate tables, so refuse to touch anything that is not a test database.
    assert psycopg.conninfo.conninfo_to_dict(DSN)["dbname"].endswith("_test")
    monkeypatch.setenv("NETWORK_KPI_DSN", DSN)
    pipeline.init_db()
    with pipeline.connect() as conn:
        conn.execute(
            "TRUNCATE raw.cell_kpi, core.cell_kpi_hourly, mart.region_kpi_daily, ops.quality_result"
        )


def query(sql, *params):
    with pipeline.connect() as conn:
        return conn.execute(sql, params).fetchall()


def snapshot():
    return (
        query("SELECT * FROM core.cell_kpi_hourly ORDER BY hour_start, cell_id"),
        query("SELECT * FROM mart.region_kpi_daily ORDER BY 1, 2, 3"),
    )


def test_rerun_changes_nothing():
    for offset in range(4):
        pipeline.run_hour(HOUR + timedelta(hours=offset))
    before = snapshot()
    for offset in range(4):
        pipeline.run_hour(HOUR + timedelta(hours=offset))
    assert snapshot() == before


def test_duplicates_are_removed():
    rows = [r for r in generate.batch(HOUR) if r.hour_start == HOUR]
    pipeline.load_raw(HOUR, rows + rows)
    pipeline.upsert_hourly(HOUR)
    assert query("SELECT count(*) FROM core.cell_kpi_hourly") == [(len(generate.cells()),)]


def test_old_batch_never_overwrites_a_correction():
    first = next(r for r in generate.batch(HOUR) if r.hour_start == HOUR)
    later = replace(first, emitted_at=first.emitted_at + timedelta(hours=1), traffic_gb=999.0)

    pipeline.load_raw(HOUR + timedelta(hours=1), [later])
    pipeline.upsert_hourly(HOUR + timedelta(hours=1))
    pipeline.load_raw(HOUR, [first])
    pipeline.upsert_hourly(HOUR)

    assert query("SELECT traffic_gb::float FROM core.cell_kpi_hourly") == [(999.0,)]


def test_incomplete_hour_fails_and_records_why():
    rows = [r for r in generate.batch(HOUR) if r.hour_start == HOUR]
    pipeline.load_raw(HOUR, rows[:10])
    pipeline.upsert_hourly(HOUR)
    with pytest.raises(pipeline.QualityError, match="completeness"):
        pipeline.check_quality(HOUR)
    assert query("SELECT passed FROM ops.quality_result WHERE check_name = 'completeness'") == [
        (False,)
    ]


def test_invalid_values_fail():
    rows = [r for r in generate.batch(HOUR) if r.hour_start == HOUR]
    bad_cell = rows[0].cell_id  # may appear twice, so break every copy
    rows = [replace(r, prb_utilization_pct=140.0) if r.cell_id == bad_cell else r for r in rows]
    pipeline.load_raw(HOUR, rows)
    pipeline.upsert_hourly(HOUR)
    with pytest.raises(pipeline.QualityError, match="valid_range"):
        pipeline.check_quality(HOUR)


def test_daily_totals_follow_local_date():
    # 16:00 UTC is 23:00 in Jakarta, 17:00 UTC is already the next local day.
    pipeline.run_hour(datetime(2026, 1, 15, 16, tzinfo=UTC))
    pipeline.run_hour(datetime(2026, 1, 15, 17, tzinfo=UTC))
    days = query("SELECT DISTINCT local_date::text FROM mart.region_kpi_daily ORDER BY 1")
    assert days == [("2026-01-15",), ("2026-01-16",)]


def test_failed_hour_stays_out_of_the_daily_summary():
    pipeline.run_hour(HOUR)
    before = query("SELECT sum(traffic_gb) FROM mart.region_kpi_daily")

    bad_hour = HOUR + timedelta(hours=1)
    rows = [r for r in generate.batch(bad_hour) if r.hour_start == bad_hour]
    pipeline.load_raw(bad_hour, rows[:10])
    pipeline.upsert_hourly(bad_hour)
    with pytest.raises(pipeline.QualityError):
        pipeline.check_quality(bad_hour)

    # The next hour rebuilds the whole day from the hourly table.
    pipeline.build_daily(HOUR)
    assert query("SELECT sum(traffic_gb) FROM mart.region_kpi_daily") == before
