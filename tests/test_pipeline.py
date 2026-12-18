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
    # No incidents unless a test asks for one.
    monkeypatch.setattr(generate, "incident", lambda hour: None)
    pipeline.init_db()
    with pipeline.connect() as conn:
        conn.execute(
            """
            TRUNCATE raw.cell_kpi, core.cell_kpi_hourly, mart.region_kpi_daily,
                     ops.quality_result, ops.batch_run
            """
        )


def query(sql, *params):
    with pipeline.connect() as conn:
        return conn.execute(sql, params).fetchall()


def snapshot():
    return (
        query("SELECT * FROM core.cell_kpi_hourly ORDER BY hour_start, cell_id"),
        query("SELECT * FROM mart.region_kpi_daily ORDER BY 1, 2, 3"),
        query("SELECT * FROM ops.quality_result ORDER BY 1, 2"),
    )


def hour_rows(hour=HOUR):
    return [r for r in generate.batch(hour) if r.hour_start == hour]


def status(hour=HOUR):
    return query("SELECT status FROM ops.hour_status WHERE hour_start = %s", hour)[0][0]


def plan_incident(monkeypatch, kind, target):
    planned = generate.Incident(kind, target)
    monkeypatch.setattr(generate, "incident", lambda hour: planned if hour == HOUR else None)


def test_rerun_changes_nothing(monkeypatch):
    plan_incident(monkeypatch, "late_region", "Coast")
    hours = [HOUR + timedelta(hours=offset) for offset in range(5)]
    for hour in hours:
        pipeline.run_batch(hour)
    before = snapshot()
    for hour in hours:
        pipeline.run_batch(hour)
    assert snapshot() == before


def test_duplicates_are_removed_and_counted():
    rows = list(dict.fromkeys(hour_rows()))
    pipeline.run_batch(HOUR, rows + rows)
    assert query("SELECT count(*) FROM core.cell_kpi_hourly") == [(len(generate.cells()),)]
    assert query("SELECT duplicate_rows FROM ops.batch_run") == [(len(rows),)]


def test_old_batch_never_overwrites_a_correction():
    first = hour_rows()[0]
    later = replace(first, emitted_at=first.emitted_at + timedelta(hours=1), traffic_gb=999.0)
    pipeline.run_batch(HOUR + timedelta(hours=1), [later])
    pipeline.run_batch(HOUR, [first])
    assert query("SELECT traffic_gb::float FROM core.cell_kpi_hourly") == [(999.0,)]


def test_late_region_is_held_back_then_repaired(monkeypatch):
    plan_incident(monkeypatch, "late_region", "Coast")
    for offset in range(3):
        pipeline.run_batch(HOUR + timedelta(hours=offset))
        assert status() == "Held back"
    assert query("SELECT max(hours_included) FROM mart.region_kpi_daily") == [(2,)]

    pipeline.run_batch(HOUR + timedelta(hours=3))
    assert status() == "Repaired"
    assert query("SELECT problem FROM ops.quality_result WHERE repaired_batch IS NOT NULL") == [
        ("96 of 120 cells arrived",)
    ]
    # 20:00 to 23:00 local time: the repaired hour now counts as well.
    assert query("SELECT min(hours_included) FROM mart.region_kpi_daily") == [(4,)]


@pytest.mark.parametrize(
    ("kind", "target", "check"),
    [("bad_values", "D001", "Valid range"), ("lost_counter", "Suburbs", "Missing values")],
)
def test_bad_data_stays_out_of_the_daily_summary(monkeypatch, kind, target, check):
    plan_incident(monkeypatch, kind, target)
    for offset in range(4):
        pipeline.run_batch(HOUR + timedelta(hours=offset))
    assert status() == "Held back"
    assert query("SELECT check_name FROM ops.quality_result WHERE NOT passed") == [(check,)]
    assert query("SELECT DISTINCT hours_included FROM mart.region_kpi_daily") == [(3,)]


def test_daily_totals_follow_local_date():
    # 16:00 UTC is 23:00 in Jakarta, 17:00 UTC is already the next local day.
    pipeline.run_batch(datetime(2026, 1, 15, 16, tzinfo=UTC))
    pipeline.run_batch(datetime(2026, 1, 15, 17, tzinfo=UTC))
    days = query("SELECT DISTINCT local_date::text FROM mart.region_kpi_daily ORDER BY 1")
    assert days == [("2026-01-15",), ("2026-01-16",)]


def test_failed_batch_leaves_nothing_behind(monkeypatch):
    def broken(conn, batch_hour):
        raise RuntimeError("lost connection")

    monkeypatch.setattr(pipeline, "build_daily", broken)
    with pytest.raises(RuntimeError):
        pipeline.run_batch(HOUR)
    assert query("SELECT count(*) FROM raw.cell_kpi") == [(0,)]


def test_next_run_fills_the_gap_after_missed_runs():
    now = HOUR + timedelta(hours=1, minutes=10)
    assert pipeline.catch_up(2, now=now) == 2
    assert pipeline.catch_up(2, now=now) == 0

    later = now + timedelta(hours=4)  # the computer was off for four hours
    assert not pipeline.is_fresh(now=later)
    assert pipeline.catch_up(6, now=later) == 4
    assert pipeline.is_fresh(now=later)


def test_two_runs_never_overlap():
    with pipeline.connect() as other:
        other.execute("SELECT pg_advisory_xact_lock(%s)", (pipeline.RUN_LOCK,))
        assert pipeline.catch_up(3, now=HOUR + timedelta(hours=2)) == 0
