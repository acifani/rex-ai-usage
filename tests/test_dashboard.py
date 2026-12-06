"""Tests for provider workers, reply handling and the refresh loop."""

from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import cast

import pytest

import rex_ai_usage.dashboard as dashboard_module
from rex_ai_usage.config import Config
from rex_ai_usage.dashboard import Dashboard, Fetch, ProviderStatus, provider_worker
from rex_ai_usage.model import Meter, Reading, Unavailable
from rex_ai_usage.providers import PROVIDERS, Provider
from rex_ai_usage.providers.go import parse_go
from tests.helpers import load


def fresh_reply(percent: float = 10, **fields: object) -> dict[str, object]:
    return {
        "meters": [{"window": "Weekly", "percent": percent}],
        "cached": False,
        **fields,
    }


def test_apply_error_keeps_previous_reading() -> None:
    status = ProviderStatus()
    status.apply(fresh_reply())
    reading = status.reading
    status.apply({"error": "boom"})
    assert status.error == "boom"
    assert status.reading is reading


def test_apply_fresh_reading_sets_updated_at(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dashboard_module.time, "time", lambda: 1234.0)
    status = ProviderStatus()
    status.apply(fresh_reply())
    assert status.updated_at == 1234.0
    assert status.error is None


def test_apply_empty_meters_does_not_raise() -> None:
    status = ProviderStatus()
    status.apply({"meters": []})
    assert status.reading == Reading(())
    assert status.updated_at is not None


@pytest.mark.parametrize(
    "reply", [{}, {"meters": "x"}, {"meters": [1]}, {"meters": None}]
)
def test_apply_invalid_meters_raises_value_error(reply: dict) -> None:
    status = ProviderStatus()
    with pytest.raises(ValueError, match="invalid meters"):
        status.apply(reply)
    assert status.reading is None


def test_apply_cached_reply_keeps_fresh_reading() -> None:
    status = ProviderStatus()
    status.apply(fresh_reply(10))
    stamp = status.updated_at
    status.apply(fresh_reply(99, cached=True))
    assert status.reading is not None
    assert status.reading.meters[0].percent == 10
    assert status.updated_at == stamp
    assert status.error is not None
    assert "Claude" not in status.error


def test_apply_cached_reply_without_reading_is_stored() -> None:
    status = ProviderStatus()
    status.apply(fresh_reply(cached=True))
    assert status.reading is not None
    assert status.reading.cached
    assert status.updated_at is None


def test_apply_limits_from_json_percent() -> None:
    status = ProviderStatus()
    status.apply(json.loads(json.dumps(fresh_reply(100))))
    assert status.reading is not None
    assert status.reading.meters[0].limited


def test_apply_roundtrips_worker_output() -> None:
    reading = parse_go(load("go_rate_limited.json"))
    status = ProviderStatus()
    status.apply(json.loads(json.dumps(asdict(reading))))
    assert status.reading == reading


# --- Dashboard ------------------------------------------------------------


class StubProc:
    def __init__(self, status: int | None) -> None:
        self.returncode = status
        self.status = status
        self.pid = 0

    def poll(self) -> int | None:
        return self.status

    def wait(self, timeout: float | None = None) -> int:
        return 0


def stub_fetch(status: int | None, body: bytes, deadline: float) -> Fetch:
    output = tempfile.TemporaryFile()  # noqa: SIM115
    output.write(body)
    return Fetch(cast("subprocess.Popen", StubProc(status)), output, deadline)


@pytest.fixture
def dashboard(monkeypatch: pytest.MonkeyPatch) -> Dashboard:
    def no_start(*_: object) -> Fetch:
        raise OSError("not in tests")

    monkeypatch.setattr(Fetch, "start", no_start)
    board = Dashboard(Config())
    board.next_refresh = float("inf")
    return board


@pytest.mark.parametrize(
    "body",
    [
        b'{"meters": [{"bogus": 1}]}',
        b'{"meters": "x"}',
        b"not json",
        b"[1, 2]",
        b'{"meters": [{"window": "x", "percent": "y"}]}',
        b"",
    ],
)
def test_tick_survives_malformed_reply(dashboard: Dashboard, body: bytes) -> None:
    fetch = stub_fetch(0, body, 0.0)
    dashboard.fetches["claude"] = fetch
    dashboard.tick()
    assert dashboard.states["claude"].error
    assert dashboard.states["claude"].reading is None
    assert "claude" not in dashboard.fetches
    assert fetch.output.closed


def test_tick_applies_good_reply(dashboard: Dashboard) -> None:
    body = json.dumps(fresh_reply(5)).encode()
    dashboard.fetches["codex"] = stub_fetch(0, body, 0.0)
    dashboard.tick()
    state = dashboard.states["codex"]
    assert state.error is None
    assert state.reading is not None


def test_tick_failed_worker(dashboard: Dashboard) -> None:
    dashboard.fetches["go"] = stub_fetch(1, b"", 0.0)
    dashboard.tick()
    assert dashboard.states["go"].error == "Usage request failed."
    assert dashboard.states["go"].error_short == "failed"


def test_tick_timed_out_worker(
    dashboard: Dashboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dashboard_module.os, "killpg", lambda *_: None)
    fetch = stub_fetch(None, b"", -1.0)
    fetch.proc.returncode = None
    dashboard.fetches["go"] = fetch
    dashboard.tick()
    assert dashboard.states["go"].error == "Usage request timed out."
    assert dashboard.states["go"].error_short == "timed out"
    assert "go" not in dashboard.fetches
    assert fetch.output.closed


def test_tick_keeps_running_fetch(dashboard: Dashboard) -> None:
    fetch = stub_fetch(None, b"", float("inf"))
    dashboard.fetches["go"] = fetch
    dashboard.tick()
    assert dashboard.fetches["go"] is fetch
    fetch.output.close()


def test_tick_start_failure_sets_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_start(*_: object) -> Fetch:
        raise OSError("nope")

    monkeypatch.setattr(Fetch, "start", no_start)
    board = Dashboard(Config())
    board.tick()
    assert all(s.error for s in board.states.values())
    assert {s.error_short for s in board.states.values()} == {"failed"}


# --- Worker ---------------------------------------------------------------


def run_worker(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outcome: object,
) -> dict:
    def fetch() -> Reading:
        if isinstance(outcome, BaseException):
            raise outcome
        assert isinstance(outcome, Reading)
        return outcome

    monkeypatch.setitem(PROVIDERS, "go", Provider("OpenCode Go", "Go", 1, fetch))
    monkeypatch.setattr(dashboard_module.signal, "signal", lambda *_: None)
    provider_worker("go")
    return json.loads(capsys.readouterr().out)


def test_worker_unavailable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_worker(monkeypatch, capsys, Unavailable("Nope.")) == {
        "error": "Nope.",
        "error_short": "error",
    }
    reply = run_worker(monkeypatch, capsys, Unavailable("No key.", "no key"))
    assert reply == {"error": "No key.", "error_short": "no key"}


def test_worker_error_short_reaches_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    status = ProviderStatus()
    status.apply(run_worker(monkeypatch, capsys, Unavailable("No key.", "no key")))
    assert (status.error, status.error_short) == ("No key.", "no key")
    status.apply({"error": "Plain."})
    assert status.error_short == "error"


def test_worker_key_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reply = run_worker(monkeypatch, capsys, KeyError("percent"))
    assert reply["error"].startswith("Couldn't read usage")
    assert "percent" not in reply["error"]


def test_worker_missing_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_worker(monkeypatch, capsys, FileNotFoundError()) == {
        "error": "Couldn't find the go command.",
        "error_short": "not installed",
    }


def test_worker_success_roundtrip(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reading = Reading((Meter("Weekly", 100, 1796576674.0),))
    reply = run_worker(monkeypatch, capsys, reading)
    assert reply["meters"][0]["limited"] is True
    status = ProviderStatus()
    status.apply(reply)
    assert status.reading == reading


def test_on_update_receives_key_and_status(dashboard: Dashboard) -> None:
    calls: list[tuple[str, ProviderStatus]] = []
    dashboard.on_update = lambda key, state: calls.append((key, state))
    body = json.dumps(fresh_reply(5)).encode()
    dashboard.fetches["codex"] = stub_fetch(0, body, 0.0)
    dashboard.tick()
    assert calls == [("codex", dashboard.states["codex"])]
    assert dashboard.states["codex"].reading is not None


def test_on_update_skipped_when_reply_cannot_be_applied(
    dashboard: Dashboard,
) -> None:
    calls: list[str] = []
    dashboard.on_update = lambda key, state: calls.append(key)
    dashboard.fetches["claude"] = stub_fetch(0, b"not json", 0.0)
    dashboard.fetches["go"] = stub_fetch(0, b'{"meters": "x"}', 0.0)
    dashboard.tick()
    assert calls == []


def test_on_update_failure_does_not_break_tick(dashboard: Dashboard) -> None:
    def boom(key: str, state: ProviderStatus) -> None:
        raise RuntimeError("observer failed")

    dashboard.on_update = boom
    body = json.dumps(fresh_reply(5)).encode()
    fetch = stub_fetch(0, body, 0.0)
    dashboard.fetches["codex"] = fetch
    dashboard.tick()
    assert "codex" not in dashboard.fetches
    assert fetch.output.closed
    assert dashboard.states["codex"].reading is not None


def test_on_update_can_be_given_to_constructor() -> None:
    seen: list[str] = []
    board = Dashboard(Config(), on_update=lambda key, state: seen.append(key))
    assert board.on_update is not None
    board.notify("go")
    assert seen == ["go"]


def test_worker_environment_sets_pythonpath_and_strips_go_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched: list[dict] = []

    class Spawned:
        pass

    def popen(args: list[str], **kwargs: object) -> Spawned:
        launched.append({"args": args, **kwargs})
        return Spawned()

    monkeypatch.setattr(dashboard_module.subprocess, "Popen", popen)
    monkeypatch.setenv("PYTHONPATH", "/existing")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "secret")
    Fetch.start("claude", 0.0).output.close()
    Fetch.start("go", 0.0).output.close()
    claude_call, go_call = launched
    assert claude_call["args"][1:] == ["-m", "rex_ai_usage", "--provider", "claude"]
    assert (
        claude_call["env"]["PYTHONPATH"] == f"{dashboard_module.PACKAGE_ROOT}:/existing"
    )
    assert "OPENCODE_GO_API_KEY" not in claude_call["env"]
    assert go_call["env"]["OPENCODE_GO_API_KEY"] == "secret"
    assert claude_call["cwd"] == Path.home()


def test_worker_path_is_augmented(monkeypatch: pytest.MonkeyPatch) -> None:
    launched: list[dict] = []

    def popen(args: list[str], **kwargs: object) -> object:
        launched.append(kwargs)
        return object()

    monkeypatch.setattr(dashboard_module.subprocess, "Popen", popen)
    monkeypatch.setenv("PATH", "/usr/bin")
    for key in ("claude", "codex"):
        Fetch.start(key, 0.0).output.close()
    paths = [call["env"]["PATH"].split(":") for call in launched]
    assert all(p[0] == "/usr/bin" for p in paths)
    assert str(Path.home() / ".local/bin") in paths[0]


def test_worker_reports_missing_command_by_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reply = run_worker(
        monkeypatch, capsys, FileNotFoundError(2, "No such file", "/x/bin/opencode")
    )
    assert reply["error"] == "Couldn't find the opencode command."
    assert reply["error_short"] == "not installed"
