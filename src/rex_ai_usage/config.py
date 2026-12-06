"""Settings for a run and the command-line flags that choose them."""

from __future__ import annotations

import argparse
import math
from collections.abc import Sequence
from dataclasses import dataclass

PROVIDER_KEYS = ("claude", "codex", "go")
MIN_REFRESH_SECONDS = 30
MAX_REFRESH_SECONDS = 86400


@dataclass(frozen=True)
class Thresholds:
    """Percent used at which a meter turns yellow (warn) and red (critical)."""

    warn: float = 75.0
    critical: float = 90.0


@dataclass(frozen=True)
class Config:
    refresh_seconds: int = 300
    # None shows the providers that are set up.
    providers: tuple[str, ...] | None = None
    thresholds: Thresholds = Thresholds()
    alerts: bool = True
    bell: bool = True


def refresh_argument(text: str) -> int:
    try:
        seconds = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid integer: {text!r}") from None
    if not MIN_REFRESH_SECONDS <= seconds <= MAX_REFRESH_SECONDS:
        raise argparse.ArgumentTypeError(
            f"must be between {MIN_REFRESH_SECONDS} and {MAX_REFRESH_SECONDS}"
            f" seconds, got {seconds}"
        )
    return seconds


def providers_argument(text: str) -> tuple[str, ...]:
    names = tuple(name.strip() for name in text.split(","))
    valid = ", ".join(PROVIDER_KEYS)
    for name in names:
        if not name:
            raise argparse.ArgumentTypeError(
                f"empty provider name in {text!r}; valid names: {valid}"
            )
        if name not in PROVIDER_KEYS:
            raise argparse.ArgumentTypeError(
                f"unknown provider {name!r}; valid names: {valid}"
            )
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise argparse.ArgumentTypeError(f"duplicate provider: {', '.join(duplicates)}")
    return names


def percent_argument(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number: {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be a finite number, got {text!r}")
    return value


def add_arguments(parser: argparse.ArgumentParser) -> None:
    defaults = Config()
    parser.add_argument(
        "--refresh",
        type=refresh_argument,
        default=defaults.refresh_seconds,
        metavar="SECONDS",
        help=(
            f"seconds between refreshes, {MIN_REFRESH_SECONDS}-{MAX_REFRESH_SECONDS}"
            f" (default {defaults.refresh_seconds})"
        ),
    )
    parser.add_argument(
        "--providers",
        type=providers_argument,
        default=defaults.providers,
        metavar="LIST",
        help=(
            "comma-separated providers to show, in display order"
            " (default: the ones that are set up, or all if none is)"
        ),
    )
    parser.add_argument(
        "--warn",
        type=percent_argument,
        default=defaults.thresholds.warn,
        metavar="PERCENT",
        help=f"percent used that turns a meter yellow (default {defaults.thresholds.warn:g})",
    )
    parser.add_argument(
        "--critical",
        type=percent_argument,
        default=defaults.thresholds.critical,
        metavar="PERCENT",
        help=f"percent used that turns a meter red (default {defaults.thresholds.critical:g})",
    )
    parser.add_argument(
        "--no-alerts",
        action="store_false",
        dest="alerts",
        help="don't alert when a meter crosses a threshold",
    )
    parser.add_argument(
        "--no-bell",
        action="store_false",
        dest="bell",
        help="don't ring the terminal bell with alerts",
    )


def config_from_args(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> Config:
    """Build a Config from parsed arguments, exiting through the parser on bad values."""
    if not 0 < args.warn < args.critical <= 100:
        parser.error(
            f"thresholds must satisfy 0 < --warn < --critical <= 100"
            f" (got --warn {args.warn:g}, --critical {args.critical:g})"
        )
    return Config(
        refresh_seconds=args.refresh,
        providers=args.providers,
        thresholds=Thresholds(args.warn, args.critical),
        alerts=args.alerts,
        bell=args.bell,
    )


def parse_config(argv: Sequence[str] | None = None) -> Config:
    """Parse only the configuration flags; used where no other mode flags exist."""
    parser = argparse.ArgumentParser(prog="rex-ai-usage")
    add_arguments(parser)
    return config_from_args(parser, parser.parse_args(argv))
