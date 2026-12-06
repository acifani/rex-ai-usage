"""Tests for configuration parsing and how the dashboard uses it."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest

from rex_ai_usage.cli import build_parser, main
from rex_ai_usage.config import PROVIDER_KEYS, Config, Thresholds, parse_config
from rex_ai_usage.dashboard import Dashboard, Fetch
from rex_ai_usage.providers import PROVIDERS


def fails(
    capsys: pytest.CaptureFixture[str], *argv: str, message: str | None = None
) -> str:
    with pytest.raises(SystemExit) as raised:
        parse_config(argv)
    assert raised.value.code == 2
    err = capsys.readouterr().err
    assert "error:" in err
    if message:
        assert message in err
    return err


def test_defaults() -> None:
    config = parse_config([])
    assert config == Config()
    assert config.refresh_seconds == 300
    assert config.providers is None
    assert config.thresholds == Thresholds(75.0, 90.0)
    assert config.alerts and config.bell


def test_provider_keys_match_registered_providers() -> None:
    assert tuple(PROVIDERS) == PROVIDER_KEYS


def test_each_flag_is_parsed() -> None:
    config = parse_config(
        [
            "--refresh",
            "60",
            "--providers",
            "go",
            "--warn",
            "40.5",
            "--critical",
            "70",
            "--no-alerts",
            "--no-bell",
        ]
    )
    assert config == Config(60, ("go",), Thresholds(40.5, 70), False, False)


def test_no_alerts_and_no_bell_are_independent() -> None:
    assert parse_config(["--no-alerts"]) == Config(alerts=False)
    assert parse_config(["--no-bell"]) == Config(bell=False)


def test_providers_keep_order_and_tolerate_whitespace() -> None:
    assert parse_config(["--providers", "go,claude"]).providers == ("go", "claude")
    assert parse_config(["--providers", " codex , claude "]).providers == (
        "codex",
        "claude",
    )


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("claude,claude", "duplicate provider: claude"),
        ("claude,bogus", "unknown provider 'bogus'; valid names: claude, codex, go"),
        ("", "empty provider name"),
        (" ", "empty provider name"),
        ("claude,,go", "empty provider name"),
        ("claude,", "empty provider name"),
    ],
)
def test_providers_rejected(
    capsys: pytest.CaptureFixture[str], value: str, message: str
) -> None:
    fails(capsys, "--providers", value, message=message)


@pytest.mark.parametrize("value", ["30", "300", "86400"])
def test_refresh_accepts_bounds(value: str) -> None:
    assert parse_config(["--refresh", value]).refresh_seconds == int(value)


@pytest.mark.parametrize("value", ["29", "0", "-5", "86401"])
def test_refresh_out_of_range(capsys: pytest.CaptureFixture[str], value: str) -> None:
    fails(capsys, "--refresh", value, message="between 30 and 86400")


@pytest.mark.parametrize("value", ["abc", "", "1.5", "1e3"])
def test_refresh_not_an_integer(capsys: pytest.CaptureFixture[str], value: str) -> None:
    fails(capsys, "--refresh", value, message="invalid integer")


@pytest.mark.parametrize(
    ("warn", "critical"), [("1", "2"), ("0.5", "100"), ("99", "99.5"), ("50", "51")]
)
def test_threshold_bounds_accepted(warn: str, critical: str) -> None:
    config = parse_config(["--warn", warn, "--critical", critical])
    assert config.thresholds == Thresholds(float(warn), float(critical))


@pytest.mark.parametrize(
    "flags",
    [
        ["--warn", "95", "--critical", "90"],
        ["--warn", "90", "--critical", "90"],
        ["--warn", "0"],
        ["--warn", "-1"],
        ["--critical", "101"],
        ["--critical", "75"],
        ["--warn", "95"],
        ["--critical", "50"],
    ],
)
def test_threshold_ordering_and_range_rejected(
    capsys: pytest.CaptureFixture[str], flags: list[str]
) -> None:
    fails(capsys, *flags, message="0 < --warn < --critical <= 100")


@pytest.mark.parametrize("value", ["abc", "", "nan", "inf", "-inf"])
@pytest.mark.parametrize("flag", ["--warn", "--critical"])
def test_threshold_non_numeric_rejected(
    capsys: pytest.CaptureFixture[str], flag: str, value: str
) -> None:
    fails(capsys, flag, value)


def test_unknown_flag_rejected(capsys: pytest.CaptureFixture[str]) -> None:
    fails(capsys, "--bogus")


def test_cli_parser_adds_mode_flags() -> None:
    args = build_parser().parse_args(["--once", "--providers", "codex"])
    assert args.once
    assert args.provider is None
    assert args.providers == ("codex",)


def test_cli_rejects_once_with_worker_mode(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--once", "--provider", "go"])
    assert raised.value.code == 2
    assert "not allowed with" in capsys.readouterr().err


def test_cli_validates_thresholds_before_running(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--once", "--warn", "95", "--critical", "90"])
    assert raised.value.code == 2
    assert "--warn" in capsys.readouterr().err


# --- Dashboard ----------------------------------------------------------------


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    keys: list[str] = []

    def start(key: str, now: float) -> Fetch:
        keys.append(key)
        raise OSError("not in tests")

    monkeypatch.setattr(Fetch, "start", start)
    return keys


@pytest.fixture
def set_up(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Providers whose setup check passes; edit the set inside a test."""
    keys = {"claude", "codex", "go"}
    for key, provider in list(PROVIDERS.items()):
        monkeypatch.setitem(
            PROVIDERS, key, replace(provider, set_up=lambda key=key: key in keys)
        )
    return keys


def test_dashboard_default_providers_in_default_order(
    started: list[str], set_up: set[str]
) -> None:
    board = Dashboard(Config())
    assert list(board.states) == ["claude", "codex", "go"]
    board.tick()
    assert started == ["claude", "codex", "go"]


def test_dashboard_default_hides_providers_not_set_up(set_up: set[str]) -> None:
    set_up.discard("codex")
    assert list(Dashboard(Config()).states) == ["claude", "go"]


def test_dashboard_default_shows_all_when_none_set_up(set_up: set[str]) -> None:
    set_up.clear()
    assert list(Dashboard(Config()).states) == ["claude", "codex", "go"]


def test_dashboard_listed_providers_show_even_when_not_set_up(
    set_up: set[str],
) -> None:
    set_up.clear()
    assert list(Dashboard(Config(providers=("codex",))).states) == ["codex"]


def test_dashboard_uses_configured_subset_and_order(started: list[str]) -> None:
    board = Dashboard(Config(providers=("go", "claude")))
    assert list(board.states) == ["go", "claude"]
    board.tick()
    assert started == ["go", "claude"]


def test_dashboard_schedules_next_refresh_from_config(
    started: list[str], set_up: set[str]
) -> None:
    board = Dashboard(Config(refresh_seconds=45))
    board.tick()
    board.tick()
    assert started == ["claude", "codex", "go"]
    assert 40 < board.next_refresh - time.monotonic() <= 45
