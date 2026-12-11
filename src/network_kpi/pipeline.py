"""Pipeline steps. Each one can be re-run safely for the same hour."""

import os
from contextlib import contextmanager
from dataclasses import astuple
from datetime import datetime, timedelta
from importlib.resources import files

import psycopg

from network_kpi import generate

# PRB can legitimately be missing now and then; more than this suggests a broken feed.
MAX_NULL_RATIO = 0.10
MIN_COMPLETENESS = 0.95


class QualityError(RuntimeError):
    """Raised when an hour of data is not good enough to publish."""


def _sql(name: str) -> str:
    return files("network_kpi").joinpath("sql", name).read_text(encoding="utf-8")


@contextmanager
def connect():
    """Open one transaction: commit on success, roll back on any error."""
    with psycopg.connect(os.environ["NETWORK_KPI_DSN"], options="-c timezone=UTC") as conn:
        yield conn


def init_db() -> None:
    with connect() as conn:
        # Two workers may start together; CREATE ... IF NOT EXISTS alone can still race.
        conn.execute("SELECT pg_advisory_xact_lock(727001)")
        conn.execute(_sql("schema.sql"))
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO core.dim_cell (cell_id, site_id, region, technology)
                VALUES (%s, %s, %s, %s) ON CONFLICT (cell_id) DO NOTHING
                """,
                [astuple(cell) for cell in generate.cells()],
            )


def load_raw(batch_hour: datetime, rows: list[generate.Reading] | None = None) -> int:
    """Replace one batch in the raw layer."""
    batch_hour = generate.floor_hour(batch_hour)
    rows = generate.batch(batch_hour) if rows is None else rows
    with connect() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM raw.cell_kpi WHERE batch_hour = %s", (batch_hour,))
        with cur.copy("COPY raw.cell_kpi FROM STDIN") as copy:
            for row in rows:
                copy.write_row((batch_hour, *astuple(row)))
    return len(rows)


def upsert_hourly(batch_hour: datetime) -> int:
    with connect() as conn:
        params = {"batch_hour": generate.floor_hour(batch_hour)}
        return conn.execute(_sql("upsert_hourly.sql"), params).rowcount


def check_quality(batch_hour: datetime) -> None:
    """Store every check result, then fail if any check did not pass."""
    hour = generate.floor_hour(batch_hour)
    with connect() as conn:
        expected = conn.execute("SELECT count(*) FROM core.dim_cell").fetchone()[0]
        actual, nulls, invalid = conn.execute(
            """
            SELECT count(*),
                   count(*) FILTER (WHERE prb_utilization_pct IS NULL),
                   count(*) FILTER (WHERE prb_utilization_pct NOT BETWEEN 0 AND 100
                                       OR dl_throughput_mbps < 0 OR traffic_gb < 0
                                       OR call_drops > call_attempts)
            FROM core.cell_kpi_hourly WHERE hour_start = %s
            """,
            (hour,),
        ).fetchone()
        results = [
            (
                "completeness",
                actual >= expected * MIN_COMPLETENESS,
                f"{actual} of {expected} cells",
            ),
            ("null_ratio", nulls <= actual * MAX_NULL_RATIO, f"{nulls} of {actual} rows"),
            ("valid_range", invalid == 0, f"{invalid} invalid rows"),
        ]
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO ops.quality_result (hour_start, check_name, passed, detail)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (hour_start, check_name) DO UPDATE SET
                    passed = EXCLUDED.passed, detail = EXCLUDED.detail, checked_at = now()
                """,
                [(hour, *result) for result in results],
            )

    failed = [f"{name}: {detail}" for name, passed, detail in results if not passed]
    if failed:
        raise QualityError(f"{hour:%Y-%m-%d %H:%M} UTC - " + "; ".join(failed))


def build_daily(batch_hour: datetime) -> int:
    hour = generate.floor_hour(batch_hour)
    oldest = hour - timedelta(hours=generate.MAX_CORRECTION_DELAY_HOURS)
    params = {
        "first_day": oldest.astimezone(generate.LOCAL_TZ).date(),
        "last_day": hour.astimezone(generate.LOCAL_TZ).date(),
    }
    with connect() as conn:
        return conn.execute(_sql("build_daily.sql"), params).rowcount


def run_hour(batch_hour: datetime) -> None:
    load_raw(batch_hour)
    upsert_hourly(batch_hour)
    check_quality(batch_hour)
    build_daily(batch_hour)
