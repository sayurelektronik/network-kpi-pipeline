"""Pipeline steps. One batch is one transaction, and any batch can be run again."""

import logging
import os
from contextlib import contextmanager
from dataclasses import astuple
from datetime import UTC, datetime, timedelta
from importlib.resources import files

import psycopg

from network_kpi import generate

log = logging.getLogger("network_kpi")

SCHEMA_LOCK = 727001
RUN_LOCK = 727002


def _sql(name: str) -> str:
    return files("network_kpi").joinpath("sql", name).read_text(encoding="utf-8")


@contextmanager
def connect():
    """Open one transaction: commit on success, roll back on any error."""
    with psycopg.connect(os.environ["NETWORK_KPI_DSN"], options="-c timezone=UTC") as conn:
        yield conn


def init_db() -> None:
    with connect() as conn:
        # Two processes may start together; CREATE ... IF NOT EXISTS alone can still race.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
        conn.execute(_sql("schema.sql"))
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO core.dim_cell (cell_id, site_id, region, technology)
                VALUES (%s, %s, %s, %s) ON CONFLICT (cell_id) DO NOTHING
                """,
                [astuple(cell) for cell in generate.cells()],
            )


def load_raw(conn, batch_hour: datetime, rows: list[generate.Reading]) -> None:
    """Replace one batch in the raw layer, exactly as received."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM raw.cell_kpi WHERE batch_hour = %s", (batch_hour,))
        with cur.copy("COPY raw.cell_kpi FROM STDIN") as copy:
            for row in rows:
                copy.write_row((batch_hour, *astuple(row)))


def check_quality(conn, batch_hour: datetime) -> None:
    """Check every hour this batch touched, and log what changed."""
    params = {"batch_hour": batch_hour}
    conn.execute(_sql("check_quality.sql"), params)
    changes = conn.execute(
        """
        SELECT hour_start, check_name, problem, repaired_batch IS NOT NULL
        FROM ops.quality_result
        WHERE (first_failed_batch = %(batch_hour)s AND NOT passed)
           OR repaired_batch = %(batch_hour)s
        ORDER BY 1, 2
        """,
        params,
    ).fetchall()
    for hour, check, problem, repaired in changes:
        if repaired:
            log.info("REPAIRED  %s  %s (was: %s)", f"{hour:%Y-%m-%d %H:%M}", check, problem)
        else:
            log.warning("HELD BACK %s  %s: %s", f"{hour:%Y-%m-%d %H:%M}", check, problem)


def build_daily(conn, batch_hour: datetime) -> None:
    """Rebuild every local day this batch may have changed."""
    oldest = batch_hour - timedelta(hours=generate.LATE_REGION_DELAY_HOURS)
    params = {
        "first_day": oldest.astimezone(generate.LOCAL_TZ).date(),
        "last_day": batch_hour.astimezone(generate.LOCAL_TZ).date(),
    }
    conn.execute(
        "DELETE FROM mart.region_kpi_daily WHERE local_date BETWEEN %(first_day)s AND %(last_day)s",
        params,
    )
    conn.execute(_sql("build_daily.sql"), params)


def run_batch(batch_hour: datetime, rows: list[generate.Reading] | None = None) -> None:
    """Load, deduplicate, check, and publish one batch. All of it happens, or none of it."""
    batch_hour = generate.floor_hour(batch_hour)
    rows = generate.batch(batch_hour) if rows is None else rows
    with connect() as conn:
        load_raw(conn, batch_hour, rows)
        conn.execute(_sql("upsert_hourly.sql"), {"batch_hour": batch_hour})
        check_quality(conn, batch_hour)
        build_daily(conn, batch_hour)
        conn.execute(
            """
            INSERT INTO ops.batch_run (batch_hour, rows_received, duplicate_rows, late_rows)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (batch_hour) DO UPDATE SET
                rows_received  = EXCLUDED.rows_received,
                duplicate_rows = EXCLUDED.duplicate_rows,
                late_rows      = EXCLUDED.late_rows,
                finished_at    = now()
            """,
            (
                batch_hour,
                len(rows),
                len(rows) - len(set(rows)),
                sum(row.hour_start < batch_hour for row in set(rows)),
            ),
        )


def catch_up(hours: int, redo: bool = False, now: datetime | None = None) -> int:
    """Run every batch of the last `hours` hours that has not run yet, oldest first.

    A missed cron run needs no special handling: the next run picks up the gap.
    """
    end = generate.latest_batch(now or datetime.now(UTC))
    wanted = [end - timedelta(hours=offset) for offset in range(hours - 1, -1, -1)]
    with connect() as lock:
        # Held until this block ends, so a slow run and the next cron run never overlap.
        if not lock.execute("SELECT pg_try_advisory_xact_lock(%s)", (RUN_LOCK,)).fetchone()[0]:
            log.warning("Another run is still active, nothing to do")
            return 0
        done = {
            hour
            for (hour,) in lock.execute(
                "SELECT batch_hour FROM ops.batch_run WHERE batch_hour >= %s", (wanted[0],)
            )
        }
        todo = [hour for hour in wanted if redo or hour not in done]
        for hour in todo:
            run_batch(hour)
    log.info("%d batches loaded, up to %s UTC", len(todo), f"{end:%Y-%m-%d %H:%M}")
    return len(todo)


def is_fresh(now: datetime | None = None) -> bool:
    """True if the newest published batch, or the one before it, has been loaded."""
    end = generate.latest_batch(now or datetime.now(UTC))
    with connect() as conn:
        last = conn.execute("SELECT max(batch_hour) FROM ops.batch_run").fetchone()[0]
        held = conn.execute(
            "SELECT count(*) FROM ops.hour_status WHERE status = 'Held back'"
        ).fetchone()[0]
    log.info("Last batch: %s, hours held back: %d", last, held)
    return last is not None and last >= end - timedelta(hours=1)
