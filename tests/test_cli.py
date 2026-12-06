from __future__ import annotations

import curses
import io
from collections.abc import Callable

import pytest

from rex_ai_usage import cli
from rex_ai_usage.alerts import AlertMonitor
from rex_ai_usage.dashboard import Dashboard


class Tty(io.StringIO):
    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


@pytest.fixture
def launch(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Dashboard]:
    """Run main() against a fake terminal and return the Dashboard it built."""
    made: list[Dashboard] = []

    class Quiet(Dashboard):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

        def tick(self) -> None:
            return None

    def run(*argv: str) -> Dashboard:
        # Patched at call time because output capture replaces sys.stdout
        # between fixture setup and the test body.
        monkeypatch.setattr(cli.sys, "stdin", Tty())
        monkeypatch.setattr(cli.sys, "stdout", Tty())
        monkeypatch.setattr(cli, "Dashboard", Quiet)
        monkeypatch.setattr(cli.signal, "signal", lambda *args: None)
        monkeypatch.setattr(curses, "wrapper", lambda *args: None)
        cli.main(list(argv))
        return made[-1]

    return run


def test_interactive_passes_alert_observer(launch: Callable[..., Dashboard]) -> None:
    callback = launch().on_update
    assert callback is not None
    monitor = getattr(callback, "__self__", None)
    assert isinstance(monitor, AlertMonitor)
    assert monitor.bell is True
    assert monitor.stream is cli.sys.stdout


def test_no_alerts_flag_has_no_observer(launch: Callable[..., Dashboard]) -> None:
    assert launch("--no-alerts").on_update is None


def test_once_has_no_observer(launch: Callable[..., Dashboard]) -> None:
    assert launch("--once").on_update is None


def test_no_bell_flag_reaches_the_monitor(launch: Callable[..., Dashboard]) -> None:
    monitor = getattr(launch("--no-bell").on_update, "__self__", None)
    assert isinstance(monitor, AlertMonitor)
    assert monitor.bell is False
