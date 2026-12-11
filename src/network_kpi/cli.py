"""Command line: create the tables or backfill recent hours."""

import argparse
from datetime import UTC, datetime, timedelta

from network_kpi import generate, pipeline


def main() -> None:
    parser = argparse.ArgumentParser(prog="network-kpi")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create schemas, tables, and the cell list")
    backfill = commands.add_parser("backfill", help="load the most recent complete hours")
    backfill.add_argument("--hours", type=int, default=168)
    args = parser.parse_args()

    pipeline.init_db()
    if args.command == "backfill":
        end = generate.floor_hour(datetime.now(UTC))
        for offset in range(args.hours, 0, -1):
            pipeline.run_hour(end - timedelta(hours=offset))
        print(f"Loaded {args.hours} hours up to {end:%Y-%m-%d %H:%M} UTC")


if __name__ == "__main__":
    main()
