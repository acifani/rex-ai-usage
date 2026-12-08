"""Tests for Go usage parsing and fetching."""

from __future__ import annotations

import io
import json
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

import rex_ai_usage.providers.go as go_module
from rex_ai_usage.model import Unavailable, month_before
from rex_ai_usage.providers.go import (
    GO_KEY,
    fetch_go,
    go_configured,
    go_key,
    parse_go,
)
from tests.helpers import load, utc


def test_parse_go_iso() -> None:
    rolling, weekly, monthly = parse_go(load("go_iso.json")).meters
    assert [m.window for m in (rolling, weekly, monthly)] == [
        "5-hour",
        "Weekly",
        "Monthly",
    ]
    assert rolling.percent == 12.5
    assert rolling.resets_at == utc(2026, 12, 6, 18)
    assert weekly.resets_at == utc(2026, 12, 9, 22)
    assert monthly.resets_at == utc(2026, 12, 31)
    assert not any(m.limited for m in (rolling, weekly, monthly))


def test_parse_go_durations() -> None:
    rolling, weekly, monthly = parse_go(load("go_iso.json")).meters
    assert rolling.duration == 5 * 3600
    assert weekly.duration == 7 * 86400
    assert monthly.duration == monthly.resets_at - month_before(monthly.resets_at)


def test_parse_go_monthly_without_reset_has_no_duration() -> None:
    (meter,) = parse_go({"usage": {"monthly": {"percent": 1}}}).meters
    assert meter.duration is None


@pytest.mark.parametrize("name", ["go_epoch_seconds.json", "go_epoch_millis.json"])
def test_parse_go_epoch(name: str) -> None:
    (meter,) = parse_go(load(name)).meters
    assert meter.resets_at == 1796579400


def test_parse_go_missing_window_is_skipped() -> None:
    reading = parse_go(load("go_missing_window.json"))
    assert [m.window for m in reading.meters] == ["5-hour", "Monthly"]


def test_parse_go_rate_limited() -> None:
    rolling, weekly = parse_go(load("go_rate_limited.json")).meters
    assert rolling.limited
    assert rolling.percent == 80
    assert not weekly.limited


@pytest.mark.parametrize(
    "payload", [load("go_empty.json"), {}, [], None, {"usage": []}]
)
def test_parse_go_without_windows(payload: object) -> None:
    with pytest.raises(Unavailable, match="no usage limits"):
        parse_go(payload)


@pytest.mark.parametrize("resets_at", ["nonsense", None, True, [], {}, float("inf")])
def test_parse_go_bad_reset_is_ignored(resets_at: object) -> None:
    payload = {"usage": {"rolling": {"percent": 5, "resetsAt": resets_at}}}
    (meter,) = parse_go(payload).meters
    assert meter.resets_at is None


def test_parse_go_malformed_percent_raises() -> None:
    with pytest.raises(ValueError, match="percentage"):
        parse_go({"usage": {"rolling": {"percent": "12"}}})


class FakeOpener:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome

    def open(self, request: object, timeout: float) -> io.BytesIO:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return io.BytesIO(json.dumps(self.outcome).encode())


def patch_opener(monkeypatch: pytest.MonkeyPatch, outcome: object) -> None:
    monkeypatch.setenv(GO_KEY, "test-key")
    monkeypatch.setattr(
        go_module.urllib.request, "build_opener", lambda *_: FakeOpener(outcome)
    )


def test_fetch_go_success(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_opener(monkeypatch, load("go_iso.json"))
    assert len(fetch_go().meters) == 3


@pytest.mark.parametrize(
    ("code", "text", "short"),
    [
        (401, "rejected", "key rejected"),
        (403, "denied", "key rejected"),
        (429, "rate limited", "rate limited"),
        (500, "HTTP 500", "error"),
        (302, "redirected", "error"),
    ],
)
def test_fetch_go_http_errors(
    monkeypatch: pytest.MonkeyPatch, code: int, text: str, short: str
) -> None:
    error = urllib.error.HTTPError("https://example.test", code, "x", Message(), None)
    patch_opener(monkeypatch, error)
    with pytest.raises(Unavailable, match=text) as raised:
        fetch_go()
    assert raised.value.short == short


def test_fetch_go_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_opener(monkeypatch, OSError("down"))
    with pytest.raises(Unavailable, match="reach Go") as raised:
        fetch_go()
    assert raised.value.short == "offline"


def test_go_key_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(GO_KEY, "  abc123  ")
    assert go_key() == "abc123"


def test_go_key_rejects_whitespace_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(GO_KEY, "two words")
    with pytest.raises(Unavailable) as raised:
        go_key()
    assert raised.value.short == "bad key"


def test_go_configured_by_environment_or_key_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(GO_KEY, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert not go_configured()
    monkeypatch.setenv(GO_KEY, "abc123")
    assert go_configured()
    monkeypatch.delenv(GO_KEY)
    key_file = tmp_path / "rex-ai-usage" / "opencode-go-key"
    key_file.parent.mkdir()
    key_file.write_text("")
    assert go_configured()


def test_go_key_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(GO_KEY, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    with pytest.raises(Unavailable, match="No Go key") as raised:
        go_key()
    assert raised.value.short == "no key"
