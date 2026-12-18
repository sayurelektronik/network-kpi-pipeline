"""Command line. Cron calls `network-kpi run` once an hour."""

import argparse
import logging
import sys

from network_kpi import pipeline


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(prog="network-kpi")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="load every recent batch that has not run yet")
    run.add_argument("--hours", type=positive, default=24, help="how far back to look (default 24)")
    run.add_argument("--redo", action="store_true", help="run batches again even if they are done")
    commands.add_parser("status", help="exit with an error if the data is out of date")
    args = parser.parse_args()

    logging.basicConfig(
        stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s"
    )
    if args.command == "run":
        pipeline.init_db()
        pipeline.catch_up(args.hours, args.redo)
    elif not pipeline.is_fresh():
        sys.exit("Data is out of date")


if __name__ == "__main__":
    main()
