"""Command-line entry point for data acquisition and replay."""

import argparse
import json

from euroenergy.replay import run_replay
from euroenergy.scorecard import run_scorecard
from euroenergy.sources import acquire
from euroenergy.example import example


SOURCE_START = "2026-03-16T00:00Z"
SOURCE_END = "2026-03-30T00:00Z"
REPLAY_START = "2026-03-23T00:00Z"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    download = commands.add_parser("download", help="Fetch grid and market inputs")
    replay = commands.add_parser("replay", help="Clear the market and replay a grid interval")
    scorecard = commands.add_parser("scorecard", help="Compare reconstructed prices with persistence")
    commands.add_parser("example", help="Run the illustrative offline case")
    for command in (download, replay, scorecard):
        command.add_argument("--data", default="data", help="Local data directory")
        command.add_argument("--source-start", default=SOURCE_START)
        command.add_argument("--source-end", default=SOURCE_END)
    download.add_argument("--workers", type=int, default=6)
    replay.add_argument("--start", default=REPLAY_START)
    replay.add_argument("--end", default=SOURCE_END)
    replay.add_argument("--grid-interval")
    replay.add_argument("--output", default="outputs/europe-march-2026")
    scorecard.add_argument("--replay-dir", default="outputs/europe-march-2026")
    args = parser.parse_args()
    if args.command == "example":
        print(json.dumps(example(), indent=2))
    elif args.command == "download":
        receipts = acquire(args.data, args.source_start, args.source_end, args.workers)
        for outcome in ("available", "unavailable"):
            print(f"{outcome.capitalize()}: {sum(r['status'] == outcome for r in receipts)}")
        for receipt in receipts:
            if receipt["status"] == "unavailable":
                print(f"{receipt['path']}: {receipt['detail']}")
    elif args.command == "replay":
        summary = run_replay(
            args.data, args.output, args.source_start, args.source_end,
            args.start, args.end, args.grid_interval,
        )
        print(json.dumps(summary, indent=2))
    else:
        print(json.dumps(run_scorecard(args.data, args.replay_dir, args.source_start, args.source_end), indent=2))


if __name__ == "__main__":
    main()
