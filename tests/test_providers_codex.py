"""Tests for Codex usage parsing and fetching."""

from __future__ import annotations

import io
import json
import subprocess

import pytest

from rex_ai_usage import executables
from rex_ai_usage.model import Unavailable
from rex_ai_usage.providers.codex import codex_window, fetch_codex, parse_codex
from tests.helpers import load


def test_parse_codex_fixture() -> None:
    result = load("codex_rate_limits.json")
    reading = parse_codex(result)
    primary, secondary = reading.meters
    assert (primary.window, primary.percent) == ("5-hour", 0)
    assert (secondary.window, secondary.percent) == ("Weekly", 50)
    assert primary.resets_at == 1796576674
    assert secondary.resets_at == 1796927124
    assert not any(m.limited for m in reading.meters)


def test_parse_codex_durations() -> None:
    primary, secondary = parse_codex(load("codex_rate_limits.json")).meters
    assert primary.duration == 5 * 3600
    assert secondary.duration == 7 * 86400


@pytest.mark.parametrize("minutes", [None, 0, -5, True, 1.5, "300"])
def test_parse_codex_invalid_duration_is_none(minutes: object) -> None:
    window = {"usedPercent": 1, "windowDurationMins": minutes}
    (meter,) = parse_codex({"rateLimits": {"primary": window}}).meters
    assert meter.duration is None


def test_parse_codex_falls_back_to_rate_limits() -> None:
    result = load("codex_rate_limits.json")
    del result["rateLimitsByLimitId"]
    assert len(parse_codex(result).meters) == 2
    result["rateLimitsByLimitId"] = {}
    assert len(parse_codex(result).meters) == 2


def test_parse_codex_missing_windows() -> None:
    result = load("codex_rate_limits.json")
    del result["rateLimitsByLimitId"]["codex"]["primary"]
    result["rateLimitsByLimitId"]["codex"]["secondary"] = None
    with pytest.raises(Unavailable):
        parse_codex(result)
    result = load("codex_rate_limits.json")
    del result["rateLimitsByLimitId"]["codex"]["secondary"]
    (meter,) = parse_codex(result).meters
    assert meter.window == "5-hour"


@pytest.mark.parametrize("result", [{}, [], None, {"rateLimits": None}])
def test_parse_codex_empty(result: object) -> None:
    with pytest.raises(Unavailable):
        parse_codex(result)


def test_parse_codex_full_usage_is_limited() -> None:
    result = {
        "rateLimits": {"primary": {"usedPercent": 100, "windowDurationMins": 300}}
    }
    (meter,) = parse_codex(result).meters
    assert meter.limited
    assert meter.resets_at is None


class FakeStdin:
    def __init__(self) -> None:
        self.written: list[str] = []

    def write(self, text: str) -> None:
        self.written.append(text)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


class FakeProcess:
    def __init__(self, lines: list[str]) -> None:
        self.stdin = FakeStdin()
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))

    def __enter__(self) -> FakeProcess:  # noqa: PYI034
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        pass


@pytest.fixture(autouse=True)
def codex_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: "/x/codex")


def test_fetch_codex_success(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess(
        [
            json.dumps({"method": "noise"}),
            json.dumps({"id": 1, "result": {}}),
            json.dumps({"id": 2, "result": load("codex_rate_limits.json")}),
        ]
    )
    calls: list[tuple[list[str], dict]] = []

    def popen(args: list[str], **kwargs: object) -> FakeProcess:
        calls.append((args, kwargs))
        return process

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setenv("PATH", "/a:/b")
    reading = fetch_codex()
    assert calls[0][0][0] == "/x/codex"
    assert calls[0][1]["env"]["PATH"] == "/a:/b"
    assert [m.window for m in reading.meters] == ["5-hour", "Weekly"]
    methods = [json.loads(line)["method"] for line in process.stdin.written]
    assert methods == ["initialize", "initialized", "account/rateLimits/read"]


def test_fetch_codex_missing_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(executables.shutil, "which", lambda *_, **__: None)
    monkeypatch.setenv("PATH", "/a:/b")
    with pytest.raises(Unavailable) as raised:
        fetch_codex()
    assert raised.value.short == "not installed"
    assert "codex command" in str(raised.value)
    assert "/a:/b" in str(raised.value)


def test_fetch_codex_error_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess(
        [json.dumps({"id": 1, "result": {}}), json.dumps({"id": 2, "error": {}})]
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *_, **__: process)
    with pytest.raises(Unavailable) as raised:
        fetch_codex()
    assert raised.value.short == "sign in"


def test_fetch_codex_server_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess([json.dumps({"id": 1, "result": {}})])
    monkeypatch.setattr(subprocess, "Popen", lambda *_, **__: process)
    with pytest.raises(Unavailable):
        fetch_codex()


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        (300, "5-hour"),
        (60, "1-hour"),
        (1440, "Daily"),
        (10080, "Weekly"),
        (2880, "2-day"),
        (90, "90-min"),
        (0, "fallback"),
        (-5, "fallback"),
        (None, "fallback"),
        (True, "fallback"),
        ("300", "fallback"),
    ],
)
def test_codex_window(minutes: object, expected: str) -> None:
    assert codex_window(minutes, "fallback") == expected
