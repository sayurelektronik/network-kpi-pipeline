"""Synthetic source system.

Every value is derived from a seed, so the same hour always produces the same
rows. The source misbehaves on purpose, the way real feeds do:

* some rows are sent twice;
* some rows are corrected one or two hours later;
* sometimes a whole region arrives three hours late;
* sometimes a site reports impossible values, or a region loses a counter.
"""

import math
import random
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Asia/Jakarta")
SITES = {"Downtown": 6, "Suburbs": 7, "Industrial": 3, "Coast": 4}
SECTORS = (1, 2, 3)

# The source publishes an hour five minutes after it ends.
PUBLISH_DELAY = timedelta(hours=1, minutes=5)
DUPLICATE_RATE = 0.02
CORRECTION_RATE = 0.05
NULL_RATE = 0.01
MAX_CORRECTION_DELAY_HOURS = 2
LATE_REGION_DELAY_HOURS = 3


@dataclass(frozen=True)
class Cell:
    cell_id: str
    site_id: str
    region: str
    technology: str


@dataclass(frozen=True)
class Reading:
    cell_id: str
    hour_start: datetime
    emitted_at: datetime
    prb_utilization_pct: float | None
    active_users: int
    dl_throughput_mbps: float
    traffic_gb: float
    call_attempts: int
    call_drops: int


@dataclass(frozen=True)
class Incident:
    kind: str  # late_region, bad_values, or lost_counter
    target: str  # a region, or a site for bad_values

    def hits(self, cell: Cell) -> bool:
        return self.target in (cell.region, cell.site_id)


def cells() -> list[Cell]:
    """The fictional network: 20 sites x 3 sectors x (4G + 5G) = 120 cells."""
    return [
        Cell(
            f"{region[0]}{number:03d}-{technology}-{sector}",
            f"{region[0]}{number:03d}",
            region,
            technology,
        )
        for region, sites in SITES.items()
        for number in range(1, sites + 1)
        for sector in SECTORS
        for technology in ("4G", "5G")
    ]


def floor_hour(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("Use timezone-aware datetimes")
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def latest_batch(now: datetime) -> datetime:
    """The newest hour the source has published."""
    return floor_hour(now - PUBLISH_DELAY)


def incident(hour_start: datetime) -> Incident | None:
    """What goes wrong in this hour, if anything."""
    rng = random.Random(f"incident:{hour_start.isoformat()}")
    draw = rng.random()
    if draw < 0.030:
        return Incident("late_region", rng.choice(list(SITES)))
    if draw < 0.045:
        return Incident("bad_values", rng.choice(cells()).site_id)
    if draw < 0.055:
        return Incident("lost_counter", rng.choice(list(SITES)))
    return None


def _bump(hour: int, peak: float, width: float) -> float:
    """A smooth daily peak that wraps around midnight."""
    distance = abs(hour - peak)
    distance = min(distance, 24 - distance)
    return math.exp(-((distance / width) ** 2) / 2)


def demand(region: str, hour_start: datetime) -> float:
    """Traffic level from 0 to 1. Each region follows the people who use it."""
    local = hour_start.astimezone(LOCAL_TZ)
    hour, weekend = local.hour, local.weekday() >= 5
    if region == "Downtown":  # offices: busy at lunch, quiet at weekends
        level = 0.10 + 0.80 * _bump(hour, 13, 3.5) + 0.20 * _bump(hour, 19, 2)
        level *= 0.45 if weekend else 1
    elif region == "Suburbs":  # homes: a morning bump, then a long evening
        level = 0.12 + 0.30 * _bump(hour, 7, 1.5) + 0.80 * _bump(hour, 20.5, 2.8)
        level += 0.20 * _bump(hour, 13, 4) if weekend else 0
    elif region == "Industrial":  # two shifts on weekdays
        level = 0.15 if weekend else 0.15 + 0.50 * (6 <= hour < 22)
    else:  # Coast: day trippers at weekends
        level = 0.12 + (0.85 if weekend else 0.30) * _bump(hour, 16, 3.8)
    day = random.Random(f"day:{region}:{local.date()}")
    return min(1.0, level * day.uniform(0.88, 1.12))


def _reading(cell: Cell, hour_start: datetime) -> Reading:
    """The final values for one cell and hour, before duplicates and delays."""
    capacity = random.Random(f"cell:{cell.cell_id}").uniform(35, 80)
    rng = random.Random(f"kpi:{cell.cell_id}:{hour_start.isoformat()}")
    is_5g = cell.technology == "5G"

    load = 10 + capacity * demand(cell.region, hour_start) + rng.gauss(0, 3)
    prb = round(min(100.0, max(1.0, load * (0.7 if is_5g else 1.0))), 2)
    users = max(1, round(prb * (1.2 if is_5g else 2.0) + rng.gauss(0, 5)))
    peak = 280 if is_5g else 45
    throughput = round(max(0.5, peak * (1 - prb / 115) + rng.gauss(0, peak * 0.05)), 2)
    traffic = round(prb * (0.9 if is_5g else 0.35) * rng.uniform(0.8, 1.2), 2)
    attempts = users * 8
    drop_rate = 0.002 + (0.02 if prb > 80 else 0.0)
    drops = sum(rng.random() < drop_rate for _ in range(attempts))
    reported_prb = None if rng.random() < NULL_RATE else prb

    problem = incident(hour_start)
    if problem and problem.hits(cell):
        if problem.kind == "bad_values":
            reported_prb = 255.0  # a counter stuck at its maximum
        elif problem.kind == "lost_counter":
            reported_prb = None

    return Reading(
        cell_id=cell.cell_id,
        hour_start=hour_start,
        emitted_at=hour_start + PUBLISH_DELAY,
        prb_utilization_pct=reported_prb,
        active_users=users,
        dl_throughput_mbps=throughput,
        traffic_gb=traffic,
        call_attempts=attempts,
        call_drops=drops,
    )


def _rows_sent(cell: Cell, hour_start: datetime, delay: int) -> list[Reading]:
    """What the source sends about one cell and hour, `delay` hours after the first try."""
    sent_at = hour_start + PUBLISH_DELAY + timedelta(hours=delay)
    problem = incident(hour_start)
    if problem and problem.kind == "late_region" and problem.hits(cell):
        if delay != LATE_REGION_DELAY_HOURS:
            return []
        return [replace(_reading(cell, hour_start), emitted_at=sent_at)]

    event = random.Random(f"event:{cell.cell_id}:{hour_start.isoformat()}")
    corrected = event.random() < CORRECTION_RATE
    correction_delay = event.randint(1, MAX_CORRECTION_DELAY_HOURS)
    duplicated = event.random() < DUPLICATE_RATE
    if delay == 0:
        return [_reading(cell, hour_start)] * (2 if duplicated else 1)
    if corrected and delay == correction_delay:
        first = _reading(cell, hour_start)
        return [replace(first, emitted_at=sent_at, traffic_gb=round(first.traffic_gb * 1.05, 2))]
    return []


def batch(batch_hour: datetime) -> list[Reading]:
    """All rows the source sends for one batch, late rows included."""
    batch_hour = floor_hour(batch_hour)
    return [
        row
        for cell in cells()
        for delay in range(LATE_REGION_DELAY_HOURS + 1)
        for row in _rows_sent(cell, batch_hour - timedelta(hours=delay), delay)
    ]
