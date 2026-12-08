"""Tests for the pure layout functions."""

from __future__ import annotations

import json
import re
from datetime import datetime

import pytest

import rex_ai_usage.dashboard as dashboard_module
from rex_ai_usage.config import Thresholds
from rex_ai_usage.dashboard import ProviderStatus
from rex_ai_usage.layout import (
    Glyphs,
    bar_segments,
    compact_window,
    format_countdown,
    format_reset_clock,
    glyphs_for,
    once_text,
    percent_text,
    plain_text,
    render_dashboard,
    render_details,
    seg_len,
    severity,
)
from rex_ai_usage.model import Meter, Reading, Unavailable
from rex_ai_usage.providers import PROVIDERS, Provider
from tests.helpers import (
    NOW,
    A,
    T,
    U,
    failed,
    meter,
    realistic,
    scenarios,
    status,
    text_of,
)

pytestmark = pytest.mark.usefixtures("utc_timezone")


# --- Helpers ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (-5, "now"),
        (0, "now"),
        (0.5, "<1m"),
        (59, "<1m"),
        (60, "1m"),
        (45 * 60, "45m"),
        (3600, "1h"),
        (4 * 3600 + 45 * 60 + 59, "4h 45m"),
        (23 * 3600 + 59 * 60, "23h 59m"),
        (86400, "1d"),
        (2 * 86400 + 9 * 3600 + 1800, "2d 9h"),
    ],
)
def test_format_countdown(seconds: float, expected: str) -> None:
    assert format_countdown(seconds) == expected


@pytest.mark.parametrize(
    ("ahead", "expected"),
    [
        (-60, "12:59"),
        (3 * 3600 + 3000, "16:50"),
        (86399, "12:59"),
        (86400 + 3600, "Mon 14:00"),
        (5 * 86400, "Fri 13:00"),
        (6 * 86400 + 3600, "Dec 12 14:00"),
        (30 * 86400, "Jan 5 13:00"),
    ],
)
def test_format_reset_clock(ahead: float, expected: str) -> None:
    now = datetime(2026, 12, 6, 13, 0).timestamp()
    assert format_reset_clock(now + ahead, now) == expected


@pytest.mark.parametrize(
    ("percent", "limited", "expected"),
    [
        (0, False, "ok"),
        (49, False, "ok"),
        (49.9, False, "ok"),
        (50, False, "warn"),
        (79, False, "warn"),
        (80, False, "crit"),
        (100, False, "crit"),
        (10, True, "crit"),
    ],
)
def test_severity(percent: float, limited: bool, expected: str) -> None:
    assert severity(Meter("x", percent, limited=limited), T) == expected


@pytest.mark.parametrize(
    ("percent", "expected"),
    [(0, "0%"), (4.4, "4%"), (4.6, "5%"), (99.7, "99%"), (100, "100%")],
)
def test_percent_text(percent: float, expected: str) -> None:
    assert percent_text(Meter("x", percent)) == expected


def test_glyphs_follow_encoding() -> None:
    assert glyphs_for("UTF-8") is U
    assert glyphs_for("utf8") is U
    assert glyphs_for("ANSI_X3.4-1968") is A
    assert glyphs_for("nonsense") is A
    assert glyphs_for(None) is A


def test_bars_use_partial_blocks() -> None:
    cells = bar_segments(Meter("x", 4), 10, U, T, NOW)
    assert cells == [("▍", "ok"), ("░" * 9, "track")]
    assert bar_segments(Meter("x", 100), 4, U, T, NOW) == [("████", "crit")]
    assert bar_segments(Meter("x", 0), 4, U, T, NOW) == [("░░░░", "track")]
    ascii_bar = bar_segments(Meter("x", 50), 10, A, T, NOW)
    assert ascii_bar == [("#####", "warn"), ("-----", "track")]


def paced(percent: float, elapsed: float, cells: int, glyphs: Glyphs = U) -> list:
    meter = Meter("x", percent, NOW + 1000 * (1 - elapsed), None, False, 1000)
    return bar_segments(meter, cells, glyphs, T, NOW)


def bar_text(segments: list) -> str:
    return "".join(text for text, _ in segments)


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (0, "│░░░░░░░░░"),
        (0.5, "░░░░░│░░░░"),
        (0.99, "░░░░░░░░░│"),
        (0.999, "░░░░░░░░░│"),
    ],
)
def test_pace_marker_position(elapsed: float, expected: str) -> None:
    assert bar_text(paced(0, elapsed, 10)) == expected
    assert ("│", "pace") in paced(0, elapsed, 10)


def test_pace_marker_replaces_partial_fill_cell() -> None:
    segments = paced(25, 0.25, 10)
    assert segments == [("██", "ok"), ("│", "pace"), ("░" * 7, "track")]


def test_pace_marker_in_ascii() -> None:
    assert bar_text(paced(50, 0.25, 10, A)) == "##|##-----"


def test_no_pace_marker_without_duration_or_after_reset() -> None:
    plain = Meter("x", 50, NOW + 100)
    assert bar_text(bar_segments(plain, 10, U, T, NOW)) == "█████░░░░░"
    stale = Meter("x", 50, NOW - 1, None, False, 1000)
    assert bar_text(bar_segments(stale, 10, U, T, NOW)) == "█████░░░░░"


@pytest.mark.parametrize("cells", [1, 4, 5, 12])
def test_pace_marker_needs_five_cells_and_keeps_width(cells: int) -> None:
    text = bar_text(paced(50, 0.5, cells))
    assert len(text) == cells
    assert ("│" in text) == (cells >= 5)


def test_details_show_elapsed_percent() -> None:
    session = Meter("Session", 40, NOW + 7200, None, False, 18000)
    states = {"claude": status(session)}
    body = "\n".join(text_of(render_details(states, set(), 120, NOW, U, T)))
    assert "resets in 2h · 15:00 · 60% elapsed" in body
    assert "17h" not in body
    ascii_body = "\n".join(text_of(render_details(states, set(), 120, NOW, A, T)))
    assert "resets in 2h - 15:00 - 60% elapsed" in ascii_body
    bare = {"claude": status(Meter("Session", 40, NOW + 7200))}
    assert "elapsed" not in "\n".join(
        text_of(render_details(bare, set(), 120, NOW, U, T))
    )


def test_details_legend_explains_pace_marker() -> None:
    body = "\n".join(text_of(render_details({}, set(), 80, NOW, U, T)))
    assert "how far into the window you are" in body


# --- Main view ----------------------------------------------------------------


def view(
    states: dict[str, ProviderStatus],
    width: int,
    height: int,
    refreshing: set[str] | None = None,
    glyphs: Glyphs = U,
    thresholds: Thresholds = T,
) -> list[str]:
    lines = render_dashboard(
        states, refreshing or set(), width, height, NOW, glyphs, thresholds
    )
    return text_of(lines)


def row1(states: dict[str, ProviderStatus], width: int, height: int = 2, **kw) -> str:
    return view(states, width, height, **kw)[0]


def meter_names(text: str) -> int:
    return len(re.findall(r"\b(?:5h|7d|30d)\b", text))


def test_main_view_is_one_horizontal_line() -> None:
    lines = view(realistic(), 120, 3)
    assert len(lines) == 3
    assert all(name in lines[0] for name in ("Claude", "Codex", "Go"))
    assert "no key" in lines[0]
    assert lines[0].count("5h") == 2
    assert "│" in lines[0]
    assert lines[2].startswith("r refresh  ? details  q quit")
    assert lines[2].endswith("updated 12:50")


def test_main_view_has_at_most_three_rows() -> None:
    assert len(view(realistic(), 100, 10)) == 3
    assert len(view(realistic(), 100, 4)) == 3
    assert len(view(realistic(), 100, 2)) == 2
    assert len(view(realistic(), 100, 1)) == 1


@pytest.mark.parametrize("width", [80, 100, 120, 160, 200])
def test_no_row_per_provider(width: int) -> None:
    for height in (1, 2, 3):
        first = row1(realistic(), width, height)
        assert all(name in first for name in ("Claude", "Codex", "Go"))


def test_main_view_roles_follow_thresholds() -> None:
    lines = render_dashboard(realistic(), set(), 120, 2, NOW, U, T)
    roles = {
        text.strip(): role for text, role in lines[0] if text.strip().endswith("%")
    }
    assert roles == {"4%": "ok", "16%": "ok", "0%": "ok", "50%": "warn"}
    custom = Thresholds(warn=40, critical=60)
    lines = render_dashboard(realistic(), set(), 120, 2, NOW, U, custom)
    assert {r for t, r in lines[0] if t.strip() == "50%"} == {"warn"}
    lines = render_dashboard(realistic(), set(), 120, 2, NOW, U, Thresholds(51, 90))
    assert {r for t, r in lines[0] if t.strip() == "50%"} == {"ok"}


def test_main_view_separators_and_error_roles() -> None:
    lines = render_dashboard(realistic(), set(), 120, 2, NOW, U, T)
    assert [r for t, r in lines[0] if "│" in t] == ["dim", "dim"]
    assert ("no key", "error") in [(t.strip(), r) for t, r in lines[0]]
    assert ("Claude", "title") in lines[0]


def test_limited_meter_is_red_with_limit_word() -> None:
    states, _ = scenarios()["go limited"]
    lines = render_dashboard(states, set(), 120, 2, NOW, U, T)
    assert "100% limit" in plain_text(lines[0])
    assert [(t.strip(), r) for t, r in lines[0] if t.strip() in ("100%", "limit")] == [
        ("100%", "limit"),
        ("limit", "limit"),
    ]


def test_bars_grow_with_width_up_to_twelve() -> None:
    def bar_cells(width: int) -> int:
        text = row1(realistic(), width, 2)
        return max(len(run) for run in re.findall(r"[█▏▎▍▌▋▊▉░│]+", text))

    assert bar_cells(200) == 12
    assert bar_cells(120) >= 10
    assert 4 <= bar_cells(80) <= 6
    assert bar_cells(100) >= bar_cells(80)


def test_wide_widths_leave_spare_room_empty() -> None:
    wide = row1(realistic(), 200, 2)
    assert len(wide.rstrip()) < 130
    assert wide.rstrip() == row1(realistic(), 160, 2).rstrip()
    assert wide.index("│") == row1(realistic(), 140, 2).index("│")


def test_spec_example_shape_at_80_columns() -> None:
    first = row1(realistic(), 80, 1)
    assert re.search(r"Claude 5h \S+ 4%", first)
    assert "Go no key" in first
    assert len(first) <= 80


def test_countdowns_align_under_meter_labels() -> None:
    first, second, _ = view(realistic(), 120, 3)
    for label, countdown in (("5h", "4h 45m"), ("7d", "5d 9h")):
        positions = [m.start() for m in re.finditer(label, first)]
        starts = [m.start() for m in re.finditer(re.escape(countdown), second)]
        assert starts and starts[0] in positions
    claude_label = first.index("5h")
    assert second[claude_label : claude_label + 6] == "4h 45m"
    codex = first.index("Codex")
    codex_label = first.index("5h", codex)
    assert second[codex_label : codex_label + 6] == "4h 11m"


def test_countdowns_inline_only_at_height_one() -> None:
    assert "4h 45m" in row1(realistic(), 160, 1)
    assert "4h 45m" not in row1(realistic(), 160, 2)
    assert "4h 45m" in view(realistic(), 160, 2)[1]
    assert "4h 45m" not in row1(realistic(), 60, 1)


def test_details_hint_on_row_two_only_without_footer() -> None:
    assert view(realistic(), 120, 2)[1].rstrip().endswith("? details")
    assert "? details" not in view(realistic(), 120, 3)[1]
    assert "? details" in view(realistic(), 120, 3)[2]


def test_footer_reports_refreshing() -> None:
    footer = view(realistic(), 100, 3, refreshing={"claude"})[2]
    assert footer.startswith("r refresh") and footer.endswith("refreshing…")


def test_refreshing_word_at_height_two_and_three() -> None:
    assert "refreshing…" in view(realistic(), 120, 2, refreshing={"go"})[1]
    third = view(realistic(), 120, 3, refreshing={"go"})
    assert "? details" not in third[1]
    assert third[1].index("refreshing…") == third[0].index("OpenCode Go")


def test_refreshing_inline_at_height_one_only_with_spare_room() -> None:
    wide = row1(realistic(), 200, 1, refreshing={"go"})
    assert wide.endswith("refreshing…")
    assert len(wide) <= 200
    tight = row1(realistic(), 80, 1, refreshing={"go"})
    assert "refreshing" not in tight
    assert meter_names(tight) == meter_names(row1(realistic(), 80, 1))


@pytest.mark.parametrize("glyphs", [U, A], ids=["unicode", "ascii"])
@pytest.mark.parametrize("name", list(scenarios()))
def test_row_one_does_not_jump_when_refreshing(name: str, glyphs: Glyphs) -> None:
    states, _ = scenarios()[name]
    for width in range(40, 201, 3):
        for height in (2, 3, 4):
            idle = row1(states, width, height, glyphs=glyphs)
            busy = row1(states, width, height, refreshing=set(states), glyphs=glyphs)
            assert idle == busy, (name, width, height)


def test_stale_and_cached_words() -> None:
    states, _ = scenarios()["stale and cached"]
    first, second = view(states, 120, 2)
    assert first.startswith("Claude")
    assert second.startswith("stale")
    assert second.index("cached") == first.index("Codex")
    assert second.index("stale", 10) == first.index("OpenCode Go")
    lines = render_dashboard(states, set(), 120, 2, NOW, U, T)
    names = {t.strip(): r for t, r in lines[0] if t.strip() in ("Claude", "Codex")}
    assert names == {"Claude": "warn", "Codex": "warn"}
    assert ("stale", "warn") in [(t.strip(), r) for t, r in lines[1]]


def test_stale_and_cached_words_inline_at_height_one() -> None:
    states, _ = scenarios()["stale and cached"]
    first = row1(states, 100, 1)
    assert "Claude stale" in first
    assert "Codex cached" in first
    assert "stale" not in view(states, 100, 2)[0]


def test_status_words_outlive_bars_and_countdowns() -> None:
    states, _ = scenarios()["stale and cached"]
    first = row1(states, 90, 1)
    assert (
        "Claude stale" in first
        and "█" not in first
        and "m" not in first.split("│")[0].replace("Claude", "")
    )
    assert "Codex cached" in first


def test_short_error_end_to_end(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fetch() -> Reading:
        raise Unavailable("Go rejected the key. Check the Go key.", "key rejected")

    monkeypatch.setitem(PROVIDERS, "go", Provider("OpenCode Go", "Go", 1, fetch))
    monkeypatch.setattr(dashboard_module.signal, "signal", lambda *_: None)
    dashboard_module.provider_worker("go")
    state = ProviderStatus()
    state.apply(json.loads(capsys.readouterr().out))
    assert state.error_short == "key rejected"
    both = {**realistic(), "go": state}
    assert "Go key rejected" in row1(both, 120, 2)
    assert "rejected the key" not in "\n".join(view(both, 120, 3))


def test_error_with_hint_when_room_and_without_when_tight() -> None:
    assert "no key (?)" in row1(realistic(), 120, 2)
    mid = row1(realistic(), 70, 2)
    assert "Go no key" in mid and "(?)" not in mid


def test_loading_line() -> None:
    states = {k: ProviderStatus() for k in PROVIDERS}
    lines = render_dashboard(states, set(PROVIDERS), 80, 3, NOW, U, T)
    assert plain_text(lines[0]) == "Loading usage…"
    assert {r for _, r in lines[0]} == {"dim"}
    assert plain_text(lines[1]) == ""
    assert plain_text(lines[2]).startswith("r refresh")
    assert row1(states, 10, 1) == "Loading…"
    assert row1(states, 3, 1) == "…"
    assert row1(states, 40, 1, glyphs=A) == "Loading usage..."


def test_all_failed_line() -> None:
    states = {
        "claude": failed("x", "sign in"),
        "codex": failed("x", "offline"),
        "go": failed("x", "no key"),
    }
    lines = render_dashboard(states, set(), 120, 1, NOW, U, T)
    text = plain_text(lines[0])
    assert text.startswith("Usage unavailable")
    assert "Claude sign in │ Codex offline │ Go no key" in text
    assert text.endswith("press ? for details")
    assert lines[0][0] == ("Usage unavailable", "error")
    medium = row1(states, 70, 1)
    assert "Claude sign in │ Codex offline │ Go no key" in medium
    assert "press ?" not in medium
    assert "Claude sign in│Codex offline│Go no key" in row1(states, 60, 1)
    assert row1(states, 25, 1) == "Usage unavailable (?)"
    assert row1(states, 15, 1) == "Unavailable ?"
    assert row1(states, 3, 1) == "!"


def test_all_failed_stays_put_while_refreshing() -> None:
    states = {k: failed("x", "offline") for k in PROVIDERS}
    assert row1(states, 100, 2) == row1(states, 100, 2, refreshing=set(PROVIDERS))


def test_mixed_loading_and_error_groups() -> None:
    states = {
        "claude": failed("x", "sign in"),
        "codex": ProviderStatus(),
        "go": ProviderStatus(),
    }
    first, second = view(states, 100, 2, refreshing={"codex", "go"})
    assert "Claude sign in" in first and "Codex" in first
    assert "loading…" in second


def test_height_one_has_no_extra_rows() -> None:
    assert len(view(realistic(), 120, 1)) == 1
    assert view(realistic(), 120, 0) == []
    assert view(realistic(), 0, 3) == []


def test_error_groups_collapse_before_meters_hide() -> None:
    states = realistic()
    hiding = False
    for width in range(130, 11, -1):
        first = row1(states, width, 1)
        hidden = re.search(r"\+\d+$", first) is not None
        if hidden:
            hiding = True
            assert "Go" not in first
        if not hiding:
            assert meter_names(first) == 4, (width, first)
    assert "Go no key" in row1(states, 60, 1)
    assert row1(states, 44, 1).endswith("│Go")
    assert "Go" not in row1(states, 36, 1)


def test_columns_hide_least_used_first_with_count() -> None:
    first = row1(realistic(), 30, 1)
    assert "50%" in first
    assert re.search(r"\+\d$", first)
    assert len(first) <= 30


@pytest.mark.parametrize("width", range(1, 130))
@pytest.mark.parametrize("height", [1, 2])
def test_never_hides_limited_before_unlimited(width: int, height: int) -> None:
    states, _ = scenarios()["go limited"]
    first = row1(states, width, height)
    if "100%" in first:
        return
    # a hidden limited meter implies no unlimited meter is left visible
    assert "1%" not in first and "5h" not in first.replace("Go", "")


def test_hidden_meters_are_least_used_first() -> None:
    states = {
        "claude": status(meter("Session", 10), meter("Weekly", 60)),
        "codex": status(meter("5-hour", 30), meter("Weekly", 80)),
        "go": status(meter("5-hour", 20), meter("Weekly", 5)),
    }
    order = [5, 10, 20, 30, 60, 80]
    for width in range(10, 120):
        first = row1(states, width, 1)
        percents = {int(p) for p in re.findall(r"(\d+)%", first)}
        match = re.search(r"\+(\d+)$", first)
        if percents and match:
            assert min(percents) >= order[int(match[1])]


def test_width_25_keeps_limited_go() -> None:
    states, _ = scenarios()["go limited"]
    first = row1(states, 25, 1)
    assert "Go" in first and "100%" in first
    assert len(first) <= 25
    assert row1(states, 25, 2).startswith(first[:5])


def test_narrow_fallbacks() -> None:
    states, _ = scenarios()["go limited"]
    assert row1(states, 11, 1) == "Go 100%! +4"
    assert row1(states, 10, 1) == "100%! +4"
    assert row1(states, 8, 1) == "100%! +4"
    assert row1(states, 5, 1) == "100%!"
    assert row1(states, 4, 1) == "+5"
    assert row1(states, 3, 1) == "+5"
    assert row1(states, 1, 1) == "+"


@pytest.mark.parametrize("height", [1, 2])
@pytest.mark.parametrize("name", list(scenarios()))
def test_wider_never_shows_less(name: str, height: int) -> None:
    states, refreshing = scenarios()[name]
    previous = (0, 0, 0)
    for width in range(20, 201):
        lines = render_dashboard(states, refreshing, width, height, NOW, U, T)
        first = plain_text(lines[0])
        bars = [len(run) for run in re.findall(r"[█▏▎▍▌▋▊▉░│]+", first)]
        count = len(re.findall(r"\d+%", first))
        countdowns = sum(
            1
            for line in lines
            for text, role in line
            if role == "dim" and re.match(r"(\d|<1m|now)", text.strip())
        )
        current = (count, min(bars, default=0), countdowns)
        assert current[0] >= previous[0] or not previous[0], (name, width, current)
        assert current[1] >= previous[1] or current[0] > previous[0], (name, width)
        assert current[2] >= previous[2], (name, width, current, previous)
        previous = current


def test_width_boundary_has_no_unused_room_for_a_meter() -> None:
    states = realistic()
    for width in range(30, 140):
        assert len(row1(states, width, 1)) <= width


def sized_views() -> list[tuple[str, int, int, Glyphs, list]]:
    out = []
    for name, (states, refreshing) in scenarios().items():
        for glyphs in (U, A):
            for width in WIDTHS_GRID:
                for height in (1, 2, 3):
                    lines = render_dashboard(
                        states, refreshing, width, height, NOW, glyphs, T
                    )
                    out.append((name, width, height, glyphs, lines))
    return out


WIDTHS_GRID = [*range(20, 201, 3), 25, 40, 60, 80, 120, 200]


NAMES = r"(?:Claude|Codex|OpenCode Go|Go)"


def test_row_one_gaps_are_fixed() -> None:
    for name, width, height, glyphs, lines in sized_views():
        first = plain_text(lines[0])
        context = (name, width, height, first)
        for match in re.finditer(re.escape(glyphs.sep), first):
            start, end = match.span()
            before, after = first[:start], first[end:]
            if before.endswith(" "):
                assert not before.endswith("  ") and after.startswith(" "), context
                assert not after.startswith("  "), context
            else:
                assert not after.startswith(" ") and after, context
        for match in re.finditer(r"(?<=\S)( {2,})(?=\S)", first):
            if re.search(NAMES + "$", first[: match.start()]):
                continue  # room kept under a name for a status word
            assert len(match[1]) == 2, context


@pytest.mark.parametrize("glyphs", [U, A], ids=["unicode", "ascii"])
def test_limited_meter_always_marked(glyphs: Glyphs) -> None:
    for name, (states, refreshing) in scenarios().items():
        shown = {
            percent_text(m)
            for state in states.values()
            if state.reading
            for m in state.reading.meters
            if m.limited
        }
        for width in range(1, 201):
            for height in (1, 2, 3, 4):
                lines = render_dashboard(
                    states, refreshing, width, height, NOW, glyphs, T
                )
                first = plain_text(lines[0])
                for text in shown:
                    for match in re.finditer(re.escape(text), first):
                        tail = first[match.end() :]
                        assert tail.startswith(("!", " limit")), (name, width, first)


def test_limited_marker_degrades_from_word_to_bang() -> None:
    states, _ = scenarios()["stale and cached"]
    wide = row1(states, 200, 1)
    assert "100% limit" in wide
    assert re.search(r"30d 100%!", row1(states, 80, 1))
    lines = render_dashboard(states, set(), 80, 1, NOW, U, T)
    assert ("100%!", "limit") in [(t.strip(), r) for t, r in lines[0]]


def test_detail_items_are_two_spaces_apart() -> None:
    for name, width, height, _, lines in sized_views():
        if height < 2:
            continue
        x = 0
        previous_end = None
        for text, role in lines[1]:
            if role != "text":
                if previous_end is not None:
                    assert x - previous_end >= 2, (name, width, height, lines[1])
                previous_end = x + len(text)
            x += len(text)


def test_compact_countdown_when_gap_is_tight() -> None:
    second = view(realistic(), 60, 2)[1]
    assert "4h 11m 5d 9h" not in second and "4h 11m 4d 2h" not in second


# --- Details ----------------------------------------------------------------


def test_details_content() -> None:
    states = {
        "claude": status(
            meter("Session", 4, 17100),
            meter("Weekly (Sonnet)", 100, 3 * 86400, limited=True),
        ),
        "codex": status(
            Meter("5-hour", 60, reset_text="tomorrow 9am"),
            error="Codex refused",
            cached=True,
        ),
        "go": failed("No Go key."),
    }
    lines = text_of(render_details(states, {"go"}, 120, NOW, U, T))
    body = "\n".join(lines)
    assert "Claude  updated 12:50 (10m ago)" in body
    assert "resets in 4h 45m · 17:45" in body
    assert "limit reached" in body
    assert "resets in 3d · Wed 13:00" in body
    assert "Codex  stale  cached  updated 12:50 (10m ago)" in body
    assert "resets tomorrow 9am" in body
    assert "Last refresh failed: Codex refused" in body
    assert "OpenCode Go  refreshing…" in body
    assert "\n  No Go key." in body
    assert "Last refresh failed: No Go key" not in body
    assert "r refresh  ? back  q quit  ↑↓ scroll" in body
    assert "under 50%" in body


def test_details_wraps_long_errors() -> None:
    states = {"go": failed("word " * 40)}
    lines = render_details(states, set(), 30, NOW, U, T, legend=False)
    assert len(lines) > 4
    assert all(seg_len(line) <= 30 for line in lines)
    assert {role for line in lines[1:] for _, role in line if role != "text"} == {
        "error"
    }


def test_details_without_legend() -> None:
    lines = render_details(realistic(), set(), 80, NOW, U, T, legend=False)
    assert "Keys" not in "\n".join(text_of(lines))


def test_once_text_is_plain_and_ascii_when_requested() -> None:
    text = once_text(realistic(), 100, NOW, A, T)
    assert text.isascii()
    assert "\x1b" not in text
    lines = text.splitlines()
    assert lines[0] == "Claude  updated 12:50 (10m ago)"
    assert lines[1].startswith("  Session  #---------")
    assert lines[1].endswith("4%  resets in 4h 45m - 17:45")
    assert "Weekly" in lines[2] and lines[2].endswith("resets in 5d 9h - Fri 22:00")
    assert lines[3] == ""
    assert lines[4] == "Codex  updated 12:50 (10m ago)"
    assert lines[-2] == "OpenCode Go"
    assert lines[-1] == "  No Go key. Set OPENCODE_GO_API_KEY or install the key file."
    assert "Keys" not in text
    unicode_text = once_text(realistic(), 100, NOW, U, T)
    assert "░" in unicode_text
    assert "\x1b" not in unicode_text


# --- Layout invariants --------------------------------------------------------

WIDTHS = [1, 2, 5, 10, 15, 20, 25, 30, 40, 60, 80, 100, 120, 160, 200]
HEIGHTS = [1, 2, 3, 4, 10]


@pytest.mark.parametrize("glyphs", [U, A], ids=["unicode", "ascii"])
@pytest.mark.parametrize("name", list(scenarios()))
def test_layout_fits_every_size(name: str, glyphs: Glyphs) -> None:
    states, refreshing = scenarios()[name]
    for width in WIDTHS:
        for height in HEIGHTS:
            lines = render_dashboard(states, refreshing, width, height, NOW, glyphs, T)
            assert len(lines) <= min(height, 3)
            for line in text_of(lines):
                assert len(line) <= width, (name, width, height, line)
                if not glyphs.unicode:
                    assert line.isascii()
        details = render_details(states, refreshing, width, NOW, glyphs, T)
        for line in text_of(details):
            assert len(line) <= width
            if not glyphs.unicode:
                assert line.isascii()


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        ("Session", "5h"),
        ("5-hour", "5h"),
        ("Daily", "1d"),
        ("Weekly", "7d"),
        ("Monthly", "30d"),
        ("2-hour", "2h"),
        ("3-day", "3d"),
        ("90-min", "90m"),
        ("Weekly (Sonnet)", "7d Sonnet"),
        ("Session (Opus)", "5h Opus"),
        ("Mystery", "Mystery"),
        ("Mystery (x)", "Mystery (x)"),
    ],
)
def test_compact_window(window: str, expected: str) -> None:
    assert compact_window(window) == expected


@pytest.mark.parametrize(
    ("percent", "limited", "expected"),
    [
        (39.9, False, "ok"),
        (40, False, "warn"),
        (59.9, False, "warn"),
        (60, False, "crit"),
        (5, True, "crit"),
    ],
)
def test_severity_follows_custom_thresholds(
    percent: float, limited: bool, expected: str
) -> None:
    thresholds = Thresholds(warn=40, critical=60)
    assert severity(Meter("x", percent, limited=limited), thresholds) == expected


def test_default_thresholds_are_75_and_90() -> None:
    thresholds = Thresholds()
    assert severity(Meter("x", 74.9), thresholds) == "ok"
    assert severity(Meter("x", 75), thresholds) == "warn"
    assert severity(Meter("x", 90), thresholds) == "crit"


def test_details_legend_shows_configured_thresholds() -> None:
    lines = render_details(
        realistic(), set(), 100, NOW, U, Thresholds(warn=62.5, critical=88)
    )
    body = "\n".join(text_of(lines))
    assert "under 62.5% used" in body
    assert "62.5% up to 88% used" in body
    assert "88% or more used" in body
    assert "under 50%" not in body


SPACED_COUNTDOWN = re.compile(r"\\b\\d+[dh] \\d+[hm]\\b")
COMPACT_COUNTDOWN = re.compile(r"\\b\\d+[dh]\\d+[hm]\\b")


@pytest.mark.parametrize("glyphs", [U, A], ids=["unicode", "ascii"])
def test_countdown_form_is_consistent_within_a_render(glyphs: Glyphs) -> None:
    for name, (states, refreshing) in scenarios().items():
        for width in range(1, 201):
            for height in (1, 2, 3, 4):
                lines = render_dashboard(
                    states, refreshing, width, height, NOW, glyphs, T
                )
                text = "\n".join(text_of(lines))
                assert not (
                    SPACED_COUNTDOWN.search(text) and COMPACT_COUNTDOWN.search(text)
                ), (name, width, height, text)
