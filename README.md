# Network KPI Pipeline

Network data arrives late, twice, or broken. This pipeline loads it every hour, keeps bad hours out of the reports, and repairs them by itself when the missing data shows up.

**Stack:** Python, PostgreSQL, cron, Grafana, Docker Compose

![Grafana dashboard: the top half shows which hours passed, were repaired, or were held back; the bottom half shows traffic and busy cells](docs/dashboard.png)

> All data is synthetic. This project generates the network, its regions, and every value. Nothing comes from a real operator.

## What happens to a bad hour

This is real output from the pipeline. At 09:00 UTC one region did not report, so the hour was held back. Three batches later its data arrived, and the hour went into the daily summary without anyone stepping in.

```text
WARNING HELD BACK 2026-12-16 09:00  Completeness: 84 of 120 cells arrived
INFO    REPAIRED  2026-12-16 09:00  Completeness (was: 84 of 120 cells arrived)
```

```mermaid
flowchart LR
    S[Synthetic source] -->|cron, every hour| R[raw<br/>as received]
    R --> C[core<br/>one row per cell and hour]
    C --> Q{3 quality<br/>checks}
    Q -- pass --> M[mart<br/>daily summary]
    Q -- fail --> H[held back]
    H -. late data arrives .-> Q
    M --> G[Grafana]
    H --> G
```

## Problems it solves

| Problem | What the pipeline does |
|---|---|
| The same row arrives twice | Keeps one version per cell and hour, and counts the duplicates |
| A correction arrives up to two hours late | Updates the hour, but only if the new row is newer than the stored one |
| A whole region arrives three hours late | Holds the hour back, then checks it again when the data arrives |
| A counter sticks at 255% or goes missing | Holds the hour back and records the reason |
| The server was off, so cron missed some runs | The next run finds the gap and loads every missing batch |
| A run crashes halfway | One batch is one transaction, so nothing is half-loaded |
| A run takes longer than an hour | A database lock stops two runs from overlapping |

The fictional network has 120 cells in four regions. Each region follows the people who use it: offices peak at lunch, suburbs in the evening, the industrial area runs in shifts, and the coast fills up at weekends.

## Run it

You need Docker.

```bash
cp .env.example .env
docker compose up -d --build --wait
```

Open http://localhost:3001 and log in as `admin` with the password from `.env`. The first start loads a week of history, and cron adds a new hour at minute 10.

```bash
docker compose logs pipeline                  # what was loaded, held back, or repaired
docker compose exec pipeline network-kpi run  # load anything missing right now
docker compose down -v                        # remove everything, including the data
```

## Run it without Docker

Install the package, point it at a PostgreSQL database, and add one line to the crontab:

```text
NETWORK_KPI_DSN=postgresql://user:password@localhost:5432/network_kpi
10 * * * * /path/to/venv/bin/network-kpi run >> /path/to/network-kpi.log 2>&1
```

`network-kpi status` exits with an error when the data is out of date, so a monitoring tool can call it.

## Where to look in the code

- [`pipeline.py`](src/network_kpi/pipeline.py): the steps of one batch, and how a run finds missing batches
- [`check_quality.sql`](src/network_kpi/sql/check_quality.sql): the three checks and the repair logic
- [`upsert_hourly.sql`](src/network_kpi/sql/upsert_hourly.sql): why an old batch can never overwrite a correction
- [`generate.py`](src/network_kpi/generate.py): the synthetic source and the faults it produces

## Tests

The 16 tests include a late region, broken values, missed cron runs, and two runs at once. The integration tests need an empty PostgreSQL database whose name ends in `_test`; without it, only the generator tests run.

```bash
pip install -e ".[dev]"
export NETWORK_KPI_TEST_DSN=postgresql://user:password@localhost:5432/network_kpi_test
pytest
```

## Limits

- The generator replaces a real source, such as an API or a file server.
- A run looks back 24 hours. After a longer outage, use `network-kpi run --hours 168`.
- Raw rows are never deleted. A real deployment needs a retention rule.
- There is no alerting; held-back hours appear in the log and on the dashboard.
