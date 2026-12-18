from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from network_kpi import generate

HOUR = datetime(2026, 1, 15, 13, tzinfo=UTC)


def test_batch_is_deterministic():
    assert generate.batch(HOUR) == generate.batch(HOUR)


def test_source_sends_duplicates_and_late_corrections():
    rows = [r for h in range(24) for r in generate.batch(HOUR + timedelta(hours=h))]
    assert any(count > 1 for count in Counter(rows).values())
    versions = {(r.cell_id, r.hour_start, r.emitted_at) for r in rows}
    assert any(n > 1 for n in Counter(v[:2] for v in versions).values())


def test_late_region_arrives_three_hours_later(monkeypatch):
    late = generate.Incident("late_region", "Coast")
    monkeypatch.setattr(generate, "incident", lambda hour: late if hour == HOUR else None)

    def coast_cells(delay):
        rows = generate.batch(HOUR + timedelta(hours=delay))
        return {r.cell_id for r in rows if r.hour_start == HOUR and r.cell_id.startswith("C")}

    assert [len(coast_cells(delay)) for delay in range(4)] == [0, 0, 0, 24]


def test_a_month_contains_every_kind_of_incident():
    found = [generate.incident(HOUR + timedelta(hours=h)) for h in range(24 * 30)]
    assert {i.kind for i in found if i} == {"late_region", "bad_values", "lost_counter"}


def test_regions_have_their_own_rhythm():
    def busiest_hour(region, day):
        midnight = datetime(2026, 1, day, tzinfo=generate.LOCAL_TZ)
        return max(range(24), key=lambda h: generate.demand(region, midnight + timedelta(hours=h)))

    thursday, saturday = 15, 17
    assert busiest_hour("Downtown", thursday) == 13
    assert busiest_hour("Suburbs", thursday) in (20, 21)
    afternoon = {
        d: datetime(2026, 1, d, 16, tzinfo=generate.LOCAL_TZ) for d in (thursday, saturday)
    }
    assert generate.demand("Coast", afternoon[saturday]) > generate.demand(
        "Coast", afternoon[thursday]
    )
    assert generate.demand("Downtown", afternoon[saturday]) < generate.demand(
        "Downtown", afternoon[thursday]
    )


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError):
        generate.floor_hour(datetime(2026, 1, 15, 13))
