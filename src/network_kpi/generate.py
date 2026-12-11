"""Synthetic source system.

Every value is derived from a seed, so the same hour always produces the same
rows. The source misbehaves on purpose, the way real feeds do:

* some rows are sent twice;
* some rows are corrected one or two hours later;
* a few measurements are missing.
"""

import math
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Asia/Jakarta")
REGIONS = ("North", "South", "East", "West")
SITES_PER_REGION = 5
SECTORS = (1, 2, 3)

DUPLICATE_RATE = 0.02
CORRECTION_RATE = 0.05
NULL_RATE = 0.01
MAX_CORRECTION_DELAY_HOURS = 2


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


def cells() -> list[Cell]:
    """The fictional network: 4 regions x 5 sites x 3 sectors x (4G + 5G)."""
    result = []
    for region in REGIONS:
        for number in range(1, SITES_PER_REGION + 1):
            site_id = f"{region[0]}{number:03d}"
            for sector in SECTORS:
                for technology in ("4G", "5G"):
                    cell_id = f"{site_id}-{technology}-{sector}"
                    result.append(Cell(cell_id, site_id, region, technology))
    return result


def floor_hour(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("Use timezone-aware datetimes")
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _demand(hour_start: datetime) -> float:
    """Traffic level from 0 to 1: lowest before dawn, highest around 20:00 local time."""
    hour = hour_start.astimezone(LOCAL_TZ).hour
    return 0.5 + 0.5 * math.cos((hour - 20) / 24 * 2 * math.pi)


def _reading(cell: Cell, hour_start: datetime, emitted_at: datetime) -> Reading:
    site = random.Random(f"site:{cell.cell_id}")
    rng = random.Random(f"kpi:{cell.cell_id}:{hour_start.isoformat()}")
    is_5g = cell.technology == "5G"

    load = 18 + site.uniform(15, 65) * _demand(hour_start) + rng.gauss(0, 4)
    prb = round(min(100.0, max(1.0, load * (0.7 if is_5g else 1.0))), 2)
    users = max(1, round(prb * (1.2 if is_5g else 2.0) + rng.gauss(0, 5)))
    peak = 280 if is_5g else 45
    throughput = round(max(0.5, peak * (1 - prb / 115) + rng.gauss(0, peak * 0.05)), 2)
    traffic = round(prb * (0.9 if is_5g else 0.35) * rng.uniform(0.8, 1.2), 2)
    attempts = users * 8
    drop_rate = 0.002 + (0.02 if prb > 80 else 0.0)
    drops = sum(rng.random() < drop_rate for _ in range(attempts))

    return Reading(
        cell_id=cell.cell_id,
        hour_start=hour_start,
        emitted_at=emitted_at,
        prb_utilization_pct=None if rng.random() < NULL_RATE else prb,
        active_users=users,
        dl_throughput_mbps=throughput,
        traffic_gb=traffic,
        call_attempts=attempts,
        call_drops=drops,
    )


def _correction(reading: Reading, delay_hours: int) -> Reading:
    """The source resends the same hour later with a slightly higher traffic figure."""
    values = dict(vars(reading))
    values["emitted_at"] = reading.emitted_at + timedelta(hours=delay_hours)
    values["traffic_gb"] = round(reading.traffic_gb * 1.05, 2)
    return Reading(**values)


def batch(batch_hour: datetime) -> list[Reading]:
    """All rows the source sends for one batch, late corrections included."""
    batch_hour = floor_hour(batch_hour)
    rows: list[Reading] = []
    for cell in cells():
        for delay in range(MAX_CORRECTION_DELAY_HOURS + 1):
            hour_start = batch_hour - timedelta(hours=delay)
            first_sent = hour_start + timedelta(hours=1, minutes=5)
            event = random.Random(f"event:{cell.cell_id}:{hour_start.isoformat()}")
            corrected = event.random() < CORRECTION_RATE
            correction_delay = event.randint(1, MAX_CORRECTION_DELAY_HOURS)
            duplicated = event.random() < DUPLICATE_RATE

            if delay == 0:
                reading = _reading(cell, hour_start, first_sent)
                rows.append(reading)
                if duplicated:
                    rows.append(reading)
            elif corrected and delay == correction_delay:
                rows.append(_correction(_reading(cell, hour_start, first_sent), delay))
    return rows
