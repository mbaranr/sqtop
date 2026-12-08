"""Command-line entry point."""

from __future__ import annotations

import argparse

from . import __version__


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="sqtop",
        description="Watch a live Slurm queue: every job, plus cluster and per-user totals.",
    )
    p.add_argument("-i", "--interval", type=float, default=5.0,
                   help="seconds between refreshes (default: 5)")
    p.add_argument("-u", "--user", help="start with the jobs table filtered to this user")
    p.add_argument("-p", "--partition", help="only this partition (passed to squeue and sinfo)")
    p.add_argument("--demo", action="store_true",
                   help="show made-up data instead of calling Slurm")
    p.add_argument("-V", "--version", action="version", version=f"sqtop {__version__}")
    args = p.parse_args(argv)

    from .app import DemoSource, SlurmSource, SqtopApp

    source = DemoSource() if args.demo else SlurmSource(args.partition)
    SqtopApp(source, interval=max(1.0, args.interval), user=args.user).run()


if __name__ == "__main__":
    main()
