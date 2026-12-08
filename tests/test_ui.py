"""Tests for the curses painter and the interactive loop."""

from __future__ import annotations

import curses
import signal

import pytest

import rex_ai_usage.ui as ui_module
from rex_ai_usage.config import Config
from rex_ai_usage.dashboard import Dashboard, Fetch
from rex_ai_usage.layout import Line
from rex_ai_usage.ui import init_colors, interactive, paint
from tests.helpers import FakeWindow, T, U, realistic

pytestmark = pytest.mark.usefixtures("utc_timezone")


# --- Painter and interactive loop ---------------------------------------------


def test_fake_window_rejects_bottom_right_cell() -> None:
    window = FakeWindow(2, 4)
    window.addnstr(0, 0, "abcd", 4)
    with pytest.raises(curses.error):
        window.addnstr(1, 0, "abcd", 4)
    with pytest.raises(curses.error):
        window.addnstr(2, 0, "a", 1)


def test_paint_clips_last_row_and_sets_attributes() -> None:
    window = FakeWindow(2, 6)
    calls: list[tuple[int, str, int]] = []
    original = window.addnstr

    def spy(y: int, x: int, text: str, n: int, attr: int = 0) -> None:
        calls.append((x, text[:n], attr))
        original(y, x, text, n, attr)

    window.addnstr = spy
    lines: list[Line] = [
        [("ab", "title"), ("cd", "dim")],
        [("wxyz", "ok"), ("qrs", "ok")],
    ]
    paint(window, lines, {"title": 1, "dim": 2, "ok": 3}, 6, 2)
    assert window.dump() == "abcd\nwxyzq"
    assert calls[0] == (0, "ab", 1)
    assert calls[1] == (2, "cd", 2)
    assert calls[-1] == (4, "q", 3)


@pytest.fixture
def quiet(monkeypatch: pytest.MonkeyPatch) -> Dashboard:
    monkeypatch.setattr(ui_module, "init_colors", lambda: dict.fromkeys(["title"], 0))
    monkeypatch.setattr(curses, "curs_set", lambda _: None)
    monkeypatch.setattr(Dashboard, "tick", lambda self: None)
    monkeypatch.setattr(ui_module, "terminal_glyphs", lambda: U)
    monkeypatch.setattr(ui_module, "terminal_lost", lambda: False)

    def no_start(*_: object) -> Fetch:
        raise AssertionError("no fetch should start")

    monkeypatch.setattr(Fetch, "start", no_start)
    board = Dashboard(Config())
    board.states.update(realistic())
    return board


def run(board: Dashboard, window: FakeWindow) -> FakeWindow:
    interactive(window, board, Config(thresholds=T))
    return window


def test_interactive_draws_dashboard_and_quits(quiet: Dashboard) -> None:
    window = run(quiet, FakeWindow(5, 100, [ord("Q")]))
    assert window.timeouts == [250]
    assert window.keypad_on
    assert window.refreshes == 1
    first = window.dumps[0].splitlines()
    assert not any(line.strip() for line in first[3:])
    assert first[0].startswith("Claude") and "Codex" in first[0]
    assert first[2].startswith("r refresh")


@pytest.mark.parametrize(
    "size", [(1, 1), (1, 20), (3, 40), (5, 80), (10, 120), (0, 0), (5, 0), (0, 5)]
)
def test_interactive_survives_any_size(quiet: Dashboard, size: tuple[int, int]) -> None:
    keys = [ord("?"), curses.KEY_DOWN, curses.KEY_END, curses.KEY_PPAGE, ord("?")]
    run(quiet, FakeWindow(*size, keys))


def test_interactive_details_scroll_and_back(quiet: Dashboard) -> None:
    keys = [
        ord("?"),
        curses.KEY_DOWN,
        curses.KEY_DOWN,
        curses.KEY_UP,
        curses.KEY_END,
        curses.KEY_HOME,
        curses.KEY_NPAGE,
        27,
    ]
    window = run(quiet, FakeWindow(6, 60, keys))
    dumps = window.dumps
    assert dumps[0].splitlines()[0].startswith("Claude 5h")  # main view first
    details_top = dumps[1].splitlines()
    assert details_top[0].startswith("Claude  updated")
    assert dumps[2] != dumps[1]  # scrolled one row
    assert dumps[2].splitlines()[0] == details_top[1]
    assert dumps[3].splitlines()[0] == details_top[1] or dumps[3] != dumps[2]
    end = dumps[5].splitlines()
    assert end[-1].strip() != "" and "Esc back" in dumps[5]
    assert dumps[6] == dumps[1]  # Home
    assert dumps[8].splitlines()[0].startswith("Claude 5h")  # Esc: main view again
    assert "Codex" in dumps[8].splitlines()[0]


def test_interactive_end_is_clamped_and_up_recovers(quiet: Dashboard) -> None:
    keys = [ord("?"), curses.KEY_END, curses.KEY_UP, curses.KEY_UP]
    window = run(quiet, FakeWindow(6, 60, keys))
    assert window.dumps[2].splitlines()[-1].strip() != ""
    assert window.dumps[3] != window.dumps[2]  # one Up from the clamped end moves


def test_interactive_resize_redraws_with_new_size(quiet: Dashboard) -> None:
    window = FakeWindow(5, 100, [curses.KEY_RESIZE, curses.KEY_RESIZE])
    window.resizes = {1: (1, 130), 2: (3, 60)}
    run(quiet, window)
    assert len(window.dumps) == 3
    assert window.dumps[0].splitlines()[0].startswith("Claude")
    assert len(window.dumps[1].splitlines()) == 1
    assert "│" in window.dumps[1]
    assert len(window.dumps[2].splitlines()) == 3


@pytest.mark.parametrize("height", [1, 2, 3, 5])
def test_interactive_main_view_rows_follow_height(
    quiet: Dashboard, height: int
) -> None:
    window = run(quiet, FakeWindow(height, 100, [ord("?"), ord("?")]))
    main, details, back = window.dumps
    shown = [line for line in main.splitlines() if line.strip()]
    assert len(shown) == min(height, 3)
    assert main.splitlines()[0].startswith("Claude 5h")
    assert "Codex" in main.splitlines()[0]
    assert details.splitlines()[0].startswith("Claude  updated")
    assert back == main


@pytest.mark.parametrize("height", [1, 2, 3, 5])
def test_interactive_resize_between_heights(quiet: Dashboard, height: int) -> None:
    window = FakeWindow(height, 90, [curses.KEY_RESIZE] * 3)
    window.resizes = {1: (height, 30), 2: (1, 120), 3: (height, 60)}
    run(quiet, window)
    assert len(window.dumps) == 4
    for dump, rows in zip(window.dumps, (height, height, 1, height)):
        assert len([line for line in dump.splitlines() if line.strip()]) <= min(rows, 3)
        assert dump.splitlines()[0].strip()


def test_interactive_refresh_key(quiet: Dashboard) -> None:
    quiet.next_refresh = 123.0
    run(quiet, FakeWindow(5, 100, [ord("r")]))
    assert quiet.next_refresh == 0.0


def test_interactive_ignores_unknown_keys_and_timeouts(quiet: Dashboard) -> None:
    window = run(quiet, FakeWindow(5, 100, [-1, ord("z"), curses.KEY_UP, 27]))
    assert window.refreshes == 5
    assert len(set(window.dumps)) == 1


def test_interactive_stops_on_signal(quiet: Dashboard) -> None:
    quiet.exit_signal = 15
    window = run(quiet, FakeWindow(5, 100, [ord("x")]))
    assert window.refreshes == 0


def test_interactive_stops_when_terminal_closes(
    quiet: Dashboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ui_module, "terminal_lost", lambda: True)
    window = run(quiet, FakeWindow(5, 100, [-1, ord("x")]))
    assert window.refreshes == 1
    assert quiet.exit_signal == signal.SIGHUP


# --- Colors -------------------------------------------------------------------


def test_init_colors_without_color_support(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(curses, "has_colors", lambda: False)
    attrs = init_colors()
    assert attrs["title"] & curses.A_BOLD
    assert attrs["crit"] & curses.A_REVERSE
    assert attrs["dim"] == curses.A_DIM
    assert attrs["ok"] == curses.A_NORMAL


def patch_color_calls(
    monkeypatch: pytest.MonkeyPatch, default_fails: bool
) -> list[tuple[int, int, int]]:
    pairs: list[tuple[int, int, int]] = []

    def use_default_colors() -> None:
        if default_fails:
            raise curses.error("no default colors")

    monkeypatch.setattr(curses, "has_colors", lambda: True)
    monkeypatch.setattr(curses, "start_color", lambda: None)
    monkeypatch.setattr(curses, "use_default_colors", use_default_colors)
    monkeypatch.setattr(
        curses, "init_pair", lambda n, fg, bg: pairs.append((n, fg, bg))
    )
    monkeypatch.setattr(curses, "color_pair", lambda n: n << 8)
    return pairs


def test_init_colors_uses_terminal_background(monkeypatch: pytest.MonkeyPatch) -> None:
    pairs = patch_color_calls(monkeypatch, default_fails=False)
    attrs = init_colors()
    assert {bg for _, _, bg in pairs} == {-1}
    assert attrs["ok"] == 1 << 8
    assert attrs["crit"] == attrs["error"] == 3 << 8
    assert attrs["limit"] & curses.A_BOLD


def test_init_colors_falls_back_to_black_background(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pairs = patch_color_calls(monkeypatch, default_fails=True)
    init_colors()
    assert {bg for _, _, bg in pairs} == {curses.COLOR_BLACK}


def test_init_colors_survives_init_pair_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_color_calls(monkeypatch, default_fails=False)

    def boom(*_: int) -> None:
        raise curses.error("nope")

    monkeypatch.setattr(curses, "init_pair", boom)
    assert init_colors()["crit"] & curses.A_REVERSE
