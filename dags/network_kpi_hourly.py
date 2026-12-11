"""Hourly DAG: load, deduplicate, check, then publish."""

from datetime import UTC, datetime, timedelta

from airflow.sdk import dag, get_current_context, task
from airflow.timetables.interval import CronDataIntervalTimetable

from network_kpi import pipeline


def batch_hour() -> datetime:
    """The hour this run is responsible for."""
    context = get_current_context()
    start = context.get("data_interval_start")
    if start is None:  # a manual run without a logical date has no data interval
        start = context["dag_run"].run_after - timedelta(hours=1)
    return start


@dag(
    schedule=CronDataIntervalTimetable("0 * * * *", timezone="UTC"),
    start_date=datetime(2026, 1, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=1)},
    tags=["network", "kpi"],
)
def network_kpi_hourly():
    @task
    def prepare_database() -> None:
        pipeline.init_db()

    @task
    def load_raw() -> int:
        return pipeline.load_raw(batch_hour())

    @task
    def upsert_hourly() -> int:
        return pipeline.upsert_hourly(batch_hour())

    # Retrying cannot fix bad data, so fail straight away and leave the mart untouched.
    @task(retries=0)
    def check_quality() -> None:
        pipeline.check_quality(batch_hour())

    @task
    def build_daily() -> int:
        return pipeline.build_daily(batch_hour())

    prepare_database() >> load_raw() >> upsert_hourly() >> check_quality() >> build_daily()


network_kpi_hourly()
