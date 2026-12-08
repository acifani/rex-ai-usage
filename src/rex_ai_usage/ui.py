"""The curses terminal: colors, painting and the interactive loop."""

from __future__ import annotations

import curses
import locale
import os
import signal
import sys
import time
from contextlib import suppress

from rex_ai_usage.config import Config
from rex_ai_usage.dashboard import Dashboard
from rex_ai_usage.layout import (
    Glyphs,
    Line,
    glyphs_for,
    render_dashboard,
    render_details,
)


def init_colors() -> dict[str, int]:
    """Map roles to curses attributes, using colors when the terminal has them."""
    mono = {
        "text": curses.A_NORMAL,
        "title": curses.A_BOLD,
        "dim": curses.A_DIM,
        "track": curses.A_DIM,
        "key": curses.A_BOLD,
        "ok": curses.A_NORMAL,
        "warn": curses.A_BOLD,
        "crit": curses.A_BOLD | curses.A_REVERSE,
        "error": curses.A_BOLD,
        "limit": curses.A_BOLD | curses.A_REVERSE,
        "pace": curses.A_BOLD,
    }
    if not curses.has_colors():
        return mono
    curses.start_color()
    background = -1
    try:
        curses.use_default_colors()
    except curses.error:
        background = curses.COLOR_BLACK
    palette = {
        1: curses.COLOR_GREEN,
        2: curses.COLOR_YELLOW,
        3: curses.COLOR_RED,
        4: curses.COLOR_CYAN,
    }
    try:
        for pair, color in palette.items():
            curses.init_pair(pair, color, background)
    except curses.error:
        return mono
    return {
        **mono,
        "ok": curses.color_pair(1),
        "warn": curses.color_pair(2),
        "crit": curses.color_pair(3),
        "error": curses.color_pair(3),
        "limit": curses.color_pair(3) | curses.A_BOLD,
        "key": curses.color_pair(4) | curses.A_BOLD,
    }


def paint(
    screen, lines: list[Line], attrs: dict[str, int], width: int, height: int
) -> None:
    """Write lines to the screen, never touching the bottom-right cell."""
    for y, line in enumerate(lines[:height]):
        limit = width - 1 if y == height - 1 else width
        x = 0
        for text, role in line:
            room = limit - x
            if room <= 0:
                break
            with suppress(curses.error):
                screen.addnstr(y, x, text, room, attrs.get(role, 0))
            x += len(text)


def terminal_lost() -> bool:
    return not os.isatty(sys.stdin.fileno())


def terminal_glyphs() -> Glyphs:
    return glyphs_for(locale.getpreferredencoding(False))


def interactive(screen, dashboard: Dashboard, config: Config) -> None:
    with suppress(curses.error):
        curses.curs_set(0)
    attrs = init_colors()
    glyphs = terminal_glyphs()
    thresholds = config.thresholds
    with suppress(curses.error):
        screen.keypad(True)
    screen.timeout(250)
    details = False
    offset = 0
    while not dashboard.exit_signal:
        dashboard.tick()
        height, width = screen.getmaxyx()
        usable = width - 1
        now = time.time()
        refreshing = set(dashboard.fetches)
        screen.erase()
        page = max(1, height - 1)
        if height > 0 and usable > 0:
            if details:
                lines = render_details(
                    dashboard.states, refreshing, usable, now, glyphs, thresholds
                )
                offset = min(max(0, offset), max(0, len(lines) - height))
                lines = lines[offset:]
            else:
                lines = render_dashboard(
                    dashboard.states,
                    refreshing,
                    usable,
                    height,
                    now,
                    glyphs,
                    thresholds,
                )
            paint(screen, lines, attrs, width, height)
        with suppress(curses.error):
            screen.refresh()
        key = screen.getch()
        if key == curses.ERR and terminal_lost():
            dashboard.stop(signal.SIGHUP, None)
            return
        if key in (ord("q"), ord("Q")):
            return
        if key in (ord("r"), ord("R")):
            dashboard.refresh()
        elif key == ord("?"):
            details = not details
            offset = 0
        elif key == curses.KEY_RESIZE:
            with suppress(curses.error, AttributeError):
                curses.update_lines_cols()
        elif details:
            if key == 27:
                details = False
            elif key == curses.KEY_UP:
                offset -= 1
            elif key == curses.KEY_DOWN:
                offset += 1
            elif key == curses.KEY_PPAGE:
                offset -= page
            elif key == curses.KEY_NPAGE:
                offset += page
            elif key == curses.KEY_HOME:
                offset = 0
            elif key == curses.KEY_END:
                offset = sys.maxsize
