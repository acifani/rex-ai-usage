"""Command-line entry point."""

from __future__ import annotations

import argparse
import curses
import locale
import os
import shutil
import signal
import sys
import time
from collections.abc import Sequence
from contextlib import suppress

from rex_ai_usage.alerts import AlertMonitor
from rex_ai_usage.config import add_arguments, config_from_args
from rex_ai_usage.dashboard import Dashboard, provider_worker
from rex_ai_usage.layout import glyphs_for, once_text
from rex_ai_usage.providers import PROVIDERS
from rex_ai_usage.ui import interactive


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rex-ai-usage", description="Show subscription usage in a Rex terminal."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--once", action="store_true", help="print one usage snapshot and exit"
    )
    mode.add_argument("--provider", choices=PROVIDERS, help=argparse.SUPPRESS)
    add_arguments(parser)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = config_from_args(parser, args)
    with suppress(locale.Error):
        locale.setlocale(locale.LC_ALL, "")
    if args.provider:
        provider_worker(args.provider)
        return 0
    if not args.once and not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("interactive mode requires a terminal; use --once")

    monitor = (
        AlertMonitor(config.thresholds, config.bell, sys.stdout)
        if config.alerts and not args.once
        else None
    )
    dashboard = Dashboard(config, monitor.observe if monitor else None)
    for signum in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, dashboard.stop)
    try:
        if args.once:
            dashboard.tick()
            while dashboard.fetches and not dashboard.exit_signal:
                time.sleep(0.05)
                dashboard.tick()
            columns = shutil.get_terminal_size((100, 24)).columns
            glyphs = glyphs_for(sys.stdout.encoding)
            print(
                once_text(
                    dashboard.states,
                    max(40, columns),
                    time.time(),
                    glyphs,
                    config.thresholds,
                )
            )
            if not dashboard.exit_signal:
                return (
                    0
                    if any(state.reading for state in dashboard.states.values())
                    else 1
                )
        else:
            os.environ.setdefault("ESCDELAY", "25")
            curses.wrapper(interactive, dashboard, config)
        return 128 + dashboard.exit_signal if dashboard.exit_signal else 0
    finally:
        dashboard.close()
