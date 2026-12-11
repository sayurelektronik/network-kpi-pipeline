from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from network_kpi import generate

HOUR = datetime(2026, 1, 15, 13, tzinfo=UTC)


def test_batch_is_deterministic():
    assert generate.batch(HOUR) == generate.batch(HOUR)


def test_every_cell_reports_each_hour():
    reported = {row.cell_id for row in generate.batch(HOUR) if row.hour_start == HOUR}
    assert reported == {cell.cell_id for cell in generate.cells()}


def test_source_sends_duplicates_and_late_corrections():
    rows = [r for h in range(24) for r in generate.batch(HOUR + timedelta(hours=h))]
    assert any(count > 1 for count in Counter(rows).values())
    versions = {(r.cell_id, r.hour_start, r.emitted_at) for r in rows}
    assert any(n > 1 for n in Counter(v[:2] for v in versions).values())


def test_evening_is_busier_than_morning():
    evening = generate.batch(datetime(2026, 1, 15, 13, tzinfo=UTC))  # 20:00 local
    morning = generate.batch(datetime(2026, 1, 15, 1, tzinfo=UTC))  # 08:00 local
    assert sum(r.traffic_gb for r in evening) > sum(r.traffic_gb for r in morning)


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError):
        generate.floor_hour(datetime(2026, 1, 15, 13))
