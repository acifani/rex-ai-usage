"""Tests for Claude usage parsing and fetching."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from rex_ai_usage import executables
from rex_ai_usage.model import Unavailable, month_before
from rex_ai_usage.providers import PROVIDERS
from rex_ai_usage.providers.claude import (
    CLAUDE_TIMEOUT,
    fetch_claude,
    parse_claude,
    parse_claude_reset,
)
from tests.helpers import FIXTURES, load, utc

NOW = utc(2026, 12, 6, 12)
NEW_YORK = ZoneInfo("America/New_York")


def ny(*args: int) -> float:
    return datetime(*args, tzinfo=NEW_YORK).timestamp()


def claude_report(text: str, **fields: object) -> dict[str, object]:
    return {"num_turns": 0, "is_error": False, "result": text, **fields}


def test_parse_claude_fixture() -> None:
    reading = parse_claude(load("claude_usage.json"), NOW)
    assert not reading.cached
    assert [(m.window, m.percent) for m in reading.meters] == [
        ("Session", 4),
        ("Weekly", 16),
    ]
    assert reading.meters[0].resets_at == ny(2026, 12, 6, 17, 50)
    assert reading.meters[1].resets_at == ny(2026, 12, 11, 22, 0)
    assert all(m.reset_text is None and not m.limited for m in reading.meters)


def test_parse_claude_live_pace_segment_keeps_reset() -> None:
    text = "Current session: 10% used · 20m of 5h · resets Dec 12, 4am (Europe/Rome)"
    (meter,) = parse_claude(claude_report(text), NOW).meters
    assert meter.window == "Session"
    assert meter.percent == 10
    assert (
        meter.resets_at
        == datetime(2026, 12, 12, 4, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
    )
    assert meter.reset_text is None
    assert meter.duration == 5 * 3600


def test_parse_claude_pace_segment_is_optional() -> None:
    plain = "Current session: 10% used · resets Dec 12, 4am (UTC)"
    paced = "Current session: 10% used · 20m of 5h · resets Dec 12, 4am (UTC)"
    expected = utc(2026, 12, 12, 4)
    assert parse_claude(claude_report(plain), NOW).meters[0].resets_at == expected
    assert parse_claude(claude_report(paced), NOW).meters[0].resets_at == expected


@pytest.mark.parametrize(
    "tail",
    [
        " · 25m of 5h",
        " - 25m of 5h",
        " ·",
        "·25m of 5h",
    ],
)
def test_parse_claude_reset_with_trailing_segment(tail: str) -> None:
    text = f"Current session: 4% used · 20m of 5h · resets 5pm (UTC){tail}"
    (meter,) = parse_claude(claude_report(text), NOW).meters
    assert meter.resets_at == utc(2026, 12, 6, 17)
    assert meter.reset_text is None


def test_parse_claude_bare_hour_keeps_text() -> None:
    text = "Current session: 4% used · resets 5"
    (meter,) = parse_claude(claude_report(text), NOW).meters
    assert meter.resets_at is None
    assert meter.reset_text == "5"


def test_parse_claude_skips_resets_word_in_pace_segment() -> None:
    text = "Current session: 4% used · pace resets daily · resets 5pm (UTC)"
    (meter,) = parse_claude(claude_report(text), NOW).meters
    assert meter.resets_at == utc(2026, 12, 6, 17)
    assert meter.reset_text is None


def test_claude_timeout_leaves_room_for_dashboard_deadline() -> None:
    assert CLAUDE_TIMEOUT > PROVIDERS["claude"].timeout


@pytest.mark.parametrize("separator", ["·", "-", "–", "—", ""])
def test_parse_claude_reset_separator_variants(separator: str) -> None:
    if separator:
        text = (
            f"Current session: 4% used {separator} 20m of 5h "
            f"{separator} resets 5pm (UTC)"
        )
    else:
        text = "Current session: 4% used resets 5pm (UTC)"
    (meter,) = parse_claude(claude_report(text), NOW).meters
    assert meter.resets_at == utc(2026, 12, 6, 17)


def test_parse_claude_accepts_spaced_and_nested_qualifiers() -> None:
    text = (
        "Current  week (Opus (1M)): 3% used\nCurrent week (Sonnet 4.5 – 1M): 4% used\n"
    )
    reading = parse_claude(claude_report(text), NOW)
    assert [m.window for m in reading.meters] == [
        "Weekly (Opus (1M))",
        "Weekly (Sonnet 4.5 – 1M)",
    ]


def test_parse_claude_durations() -> None:
    text = (
        "Current session: 1% used · resets 5pm (America/New_York)\n"
        "Current day: 1% used\n"
        "Current week: 1% used\n"
        "Current month: 1% used · resets Jan 15, 2pm (America/New_York)\n"
        "Current month (Opus): 1% used\n"
    )
    durations = [m.duration for m in parse_claude(claude_report(text), NOW).meters]
    reset = ny(2027, 1, 15, 14)
    month = reset - month_before(reset)
    assert durations == [5 * 3600, 86400, 7 * 86400, month, None]


def test_parse_claude_qualifiers_stay_distinct() -> None:
    text = (
        "Current week (all models): 10% used · resets Dec 11, 10pm (America/New_York)\n"
        "Current week (Sonnet only): 20% used · resets Dec 11, 10pm (America/New_York)\n"
        "Current week (Opus): 30% used · resets Dec 11, 10pm (America/New_York)\n"
        "Current day: 1% used\n"
        "Current month: 2% used\n"
    )
    reading = parse_claude(claude_report(text), NOW)
    assert [m.window for m in reading.meters] == [
        "Weekly",
        "Weekly (Sonnet)",
        "Weekly (Opus)",
        "Daily",
        "Monthly",
    ]


@pytest.mark.parametrize(
    "marker",
    [
        "Usage is cached.",
        "Showing last-known usage",
        "rate limited until 5pm",
        "Temporarily limiting requests",
    ],
)
def test_parse_claude_cached_markers(marker: str) -> None:
    text = f"{marker}\nCurrent session: 4% used\n"
    assert parse_claude(claude_report(text), NOW).cached


def test_parse_claude_cooling_down_without_meters() -> None:
    with pytest.raises(Unavailable, match="cooling down") as raised:
        parse_claude(claude_report("cooldown active"), NOW)
    assert raised.value.short == "cooling down"


def test_parse_claude_rejects_bad_reports() -> None:
    text = "Current session: 4% used"
    with pytest.raises(Unavailable) as raised:
        parse_claude(claude_report(text, is_error=True), NOW)
    assert raised.value.short == "sign in"
    with pytest.raises(Unavailable):
        parse_claude(claude_report(text, num_turns=1), NOW)
    with pytest.raises(Unavailable):
        parse_claude(claude_report("nothing to see"), NOW)
    with pytest.raises(Unavailable):
        parse_claude(["not", "a", "dict"], NOW)
    with pytest.raises(Unavailable):
        parse_claude({"num_turns": 0}, NOW)


def test_parse_claude_unparseable_reset_keeps_text() -> None:
    text = "Current session: 4% used · resets sometime soon"
    (meter,) = parse_claude(claude_report(text), NOW).meters
    assert meter.resets_at is None
    assert meter.reset_text == "sometime soon"


def test_parse_claude_full_usage_is_limited() -> None:
    text = "Current session: 100% used · resets 5pm (UTC)"
    (meter,) = parse_claude(claude_report(text), NOW).meters
    assert meter.limited
    assert meter.resets_at == utc(2026, 12, 6, 17)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dec 6, 5:50pm (America/New_York)", ny(2026, 12, 6, 17, 50)),
        ("Dec 11, 10pm (America/New_York)", ny(2026, 12, 11, 22)),
        ("Dec 11, 10PM (America/New_York)", ny(2026, 12, 11, 22)),
        ("Dec 6, 12am (UTC)", utc(2026, 12, 6)),
        ("Dec 7, 12am (UTC)", utc(2026, 12, 7)),
        ("Dec 7, 12pm (UTC)", utc(2026, 12, 7, 12)),
        ("Dec 6, 2027, 5:50pm (UTC)", utc(2027, 12, 6, 17, 50)),
        ("Dec 6th, 5pm (UTC)", utc(2026, 12, 6, 17)),
        ("Dec 12 at 4am (UTC)", utc(2026, 12, 12, 4)),
        ("5:50pm (UTC)", utc(2026, 12, 6, 17, 50)),
        ("11am (UTC)", utc(2026, 12, 7, 11)),
        ("at 5pm (UTC)", utc(2026, 12, 6, 17)),
        ("17:00 (UTC)", utc(2026, 12, 6, 17)),
        ("5:00 (UTC)", utc(2026, 12, 7, 5)),
        ("Dec 6, 5:50 (UTC)", utc(2026, 12, 6, 5, 50)),
        ("Fri 1pm (UTC)", utc(2026, 12, 11, 13)),
        ("Friday, 1pm (UTC)", utc(2026, 12, 11, 13)),
        ("Sunday 5pm (UTC)", utc(2026, 12, 6, 17)),
        ("Sunday 11am (UTC)", utc(2026, 12, 13, 11)),
        ("Dec 6, 5pm (Not/AZone)", None),
        ("5", None),
        ("garbage", None),
        ("", None),
        ("Foo 6, 5pm (UTC)", None),
        ("Feb 30, 5pm (UTC)", None),
        ("Dec 6, 13pm (UTC)", None),
        ("Dec 6, 5:75pm (UTC)", None),
    ],
)
def test_parse_claude_reset(text: str, expected: float | None) -> None:
    assert parse_claude_reset(text, NOW) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("in 2h", NOW + 2 * 3600),
        ("in 2h30m", NOW + 2 * 3600 + 30 * 60),
        ("in 45 minutes", NOW + 45 * 60),
        ("in 1.5 hours", NOW + 5400),
        ("in a while", None),
        ("in 2mo", None),
    ],
)
def test_parse_claude_relative_reset(text: str, expected: float | None) -> None:
    assert parse_claude_reset(text, NOW) == expected


def test_parse_claude_reset_without_zone_uses_local_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    import time

    time.tzset()
    try:
        result = parse_claude_reset("Dec 6, 10pm", NOW)
        assert (
            result
            == datetime(2026, 12, 6, 22, tzinfo=ZoneInfo("Asia/Tokyo")).timestamp()
        )
        assert parse_claude_reset("10pm", NOW) == result
    finally:
        monkeypatch.undo()
        time.tzset()


def test_parse_claude_reset_dec_to_jan_rollover() -> None:
    now = utc(2026, 12, 31, 12)
    assert parse_claude_reset("Jan 2, 5pm (UTC)", now) == utc(2027, 1, 2, 17)
    assert parse_claude_reset("Dec 6, 5pm (UTC)", NOW) == utc(2026, 12, 6, 17)
    assert parse_claude_reset("Jan 2, 5pm (UTC)", NOW) == utc(2027, 1, 2, 17)


def test_parse_claude_reset_jan_to_dec_rollover() -> None:
    now = utc(2027, 1, 2, 12)
    assert parse_claude_reset("Dec 31, 11pm (UTC)", now) == utc(2026, 12, 31, 23)


def test_parse_claude_reset_recent_past_is_kept() -> None:
    now = utc(2026, 12, 6, 18)
    assert parse_claude_reset("Dec 6, 5pm (UTC)", now) == utc(2026, 12, 6, 17)


@dataclass
class FakeRun:
    returncode: int = 0
    stdout: bytes = b""
    stderr: bytes = b""


def test_fetch_claude_success(monkeypatch: pytest.MonkeyPatch) -> None:
    stdout = (FIXTURES / "claude_usage.json").read_bytes()
    calls: list[list[str]] = []

    def run(args: list[str], **_: object) -> FakeRun:
        calls.append(args)
        return FakeRun(0, stdout)

    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: "/x/claude")
    monkeypatch.setattr(subprocess, "run", run)
    reading = fetch_claude()
    assert [m.window for m in reading.meters] == ["Session", "Weekly"]
    assert calls[0][0] == "/x/claude"


def test_fetch_claude_passes_path_in_env(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []

    def run(args: list[str], **kwargs: object) -> FakeRun:
        seen.append(kwargs)
        return FakeRun(0, (FIXTURES / "claude_usage.json").read_bytes())

    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: "/x/claude")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("PATH", "/a:/b")
    fetch_claude()
    assert seen[0]["env"]["PATH"] == "/a:/b"


def test_fetch_claude_missing_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: None)
    monkeypatch.setenv("PATH", "/a:/b")
    with pytest.raises(Unavailable) as raised:
        fetch_claude()
    assert raised.value.short == "not installed"
    assert "claude command" in str(raised.value)
    assert "/a:/b" in str(raised.value)


def test_fetch_claude_nonzero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: "/x/claude")
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: FakeRun(1, b""))
    with pytest.raises(Unavailable) as raised:
        fetch_claude()
    assert raised.value.short == "sign in"


def test_fetch_claude_unsupported_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = b"error: unknown option '--safe-mode'"
    seen: list[dict[str, object]] = []

    def run(*_: object, **kwargs: object) -> FakeRun:
        seen.append(kwargs)
        return FakeRun(1, b"", stderr)

    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: "/x/claude")
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(Unavailable) as raised:
        fetch_claude()
    assert raised.value.short == "update Claude"
    assert "Update Claude Code" in str(raised.value)
    assert seen[0]["capture_output"] is True


@pytest.mark.parametrize("stdout", [b"not json", b"\xff"])
def test_fetch_claude_bad_json(monkeypatch: pytest.MonkeyPatch, stdout: bytes) -> None:
    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: "/x/claude")
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: FakeRun(0, stdout))
    with pytest.raises(Unavailable) as raised:
        fetch_claude()
    assert raised.value.short == "bad report"


def test_fetch_claude_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, object]] = []

    def run(*_: object, **kwargs: object) -> FakeRun:
        seen.append(kwargs)
        raise subprocess.TimeoutExpired(["claude"], CLAUDE_TIMEOUT)

    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: "/x/claude")
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(Unavailable) as raised:
        fetch_claude()
    assert raised.value.short == "timed out"
    assert seen[0]["timeout"] == CLAUDE_TIMEOUT
