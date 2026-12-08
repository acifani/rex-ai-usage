"""Pure presentation: lay out provider status as lines of (text, role) segments.

Everything here takes data, a size and the current time and returns lines; only
`rex_ai_usage.ui` touches curses.
"""

from __future__ import annotations

import codecs
import re
import textwrap
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from typing import TYPE_CHECKING

from rex_ai_usage.config import Thresholds
from rex_ai_usage.model import MONTHS, Meter
from rex_ai_usage.providers import PROVIDERS

if TYPE_CHECKING:
    from rex_ai_usage.dashboard import ProviderStatus

COMPACT_WINDOWS = {
    "Session": "5h",
    "Daily": "1d",
    "Weekly": "7d",
    "Monthly": "30d",
}


def compact_window(window: str) -> str:
    period, _, rest = window.partition(" ")
    label = COMPACT_WINDOWS.get(period)
    if label is None:
        match = re.fullmatch(r"(\d+)-(min|hour|day)", period)
        if not match:
            return window
        label = f"{match[1]}{match[2][0]}"
    qualifier = rest.strip().removeprefix("(").removesuffix(")")
    return f"{label} {qualifier}" if qualifier else label


Segment = tuple[str, str]
Line = list[Segment]

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
LIMIT_WORD = "limit"
LIMIT_MARK = "!"  # follows the percent when there is no room for the word
WHEN_CAP = 10
PACE_MIN_CELLS = 5
DAY = 86400


@dataclass(frozen=True)
class Glyphs:
    fill: str
    partial: str
    track: str
    sep: str
    ellipsis: str
    dot: str
    pace: str
    unicode: bool

    def clean(self, text: str) -> str:
        return text if self.unicode else text.encode("ascii", "replace").decode()


UNICODE_GLYPHS = Glyphs("█", "▏▎▍▌▋▊▉", "░", "│", "…", "·", "│", True)
ASCII_GLYPHS = Glyphs("#", "", "-", "|", "...", "-", "|", False)


def glyphs_for(encoding: str | None) -> Glyphs:
    try:
        name = codecs.lookup(encoding or "").name
    except LookupError:
        return ASCII_GLYPHS
    return UNICODE_GLYPHS if name == "utf-8" else ASCII_GLYPHS


def format_countdown(seconds: float) -> str:
    """Return the two largest units of a duration, or "now" once it has passed."""
    if seconds <= 0:
        return "now"
    minutes = int(seconds // 60)
    if minutes < 1:
        return "<1m"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h" if hours else f"{days}d"
    if hours:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    return f"{minutes}m"


def clock(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%H:%M")


def format_reset_clock(resets_at: float, now: float) -> str:
    """Return a local reset time that is as short as its distance allows."""
    moment = datetime.fromtimestamp(resets_at)
    ahead = resets_at - now
    if ahead < DAY:
        return moment.strftime("%H:%M")
    if ahead < 6 * DAY:
        return f"{WEEKDAYS[moment.weekday()]} {moment:%H:%M}"
    return f"{MONTHS[moment.month - 1].title()} {moment.day} {moment:%H:%M}"


def severity(meter: Meter, thresholds: Thresholds) -> str:
    if meter.limited or meter.percent >= thresholds.critical:
        return "crit"
    return "warn" if meter.percent >= thresholds.warn else "ok"


def percent_text(meter: Meter) -> str:
    rounded = int(meter.percent + 0.5)
    if rounded >= 100 and meter.percent < 100:
        rounded = 99
    return f"{rounded}%"


def when_text(meter: Meter, now: float) -> str:
    if meter.resets_at is not None:
        return format_countdown(meter.resets_at - now)
    return meter.reset_text or ""


def seg_len(line: Line) -> int:
    return sum(len(text) for text, _ in line)


def trunc(text: str, width: int, glyphs: Glyphs) -> str:
    if len(text) <= width:
        return text
    if width <= len(glyphs.ellipsis):
        return text[: max(0, width)]
    return text[: width - len(glyphs.ellipsis)] + glyphs.ellipsis


def clip_line(line: Line, width: int, glyphs: Glyphs) -> Line:
    """Cut a line to width, ending in an ellipsis when something was removed."""
    if width <= 0:
        return []
    if seg_len(line) <= width:
        return line
    ellipsis = glyphs.ellipsis if width > len(glyphs.ellipsis) else ""
    keep = width - len(ellipsis)
    out: Line = []
    for text, role in line:
        if keep <= 0:
            break
        out.append((text[:keep], role))
        keep -= len(out[-1][0])
    if ellipsis and out:
        out.append((ellipsis, out[-1][1]))
    return out


def finish(lines: list[Line], width: int, glyphs: Glyphs) -> list[Line]:
    return [
        [(glyphs.clean(text), role) for text, role in clip_line(line, width, glyphs)]
        for line in lines
    ]


def plain_text(line: Line) -> str:
    return "".join(text for text, _ in line)


def bar_segments(
    meter: Meter, cells: int, glyphs: Glyphs, thresholds: Thresholds, now: float
) -> Line:
    fraction = min(max(meter.percent, 0.0), 100.0) / 100
    if glyphs.partial:
        eighths = round(fraction * cells * 8)
        if meter.percent > 0 and eighths == 0:
            eighths = 1
        full, part = divmod(eighths, 8)
        fill = glyphs.fill * full + (glyphs.partial[part - 1] if part else "")
    else:
        count = round(fraction * cells)
        if meter.percent > 0 and count == 0:
            count = 1
        fill = glyphs.fill * count
    out: Line = []
    if fill:
        out.append((fill, severity(meter, thresholds)))
    if cells > len(fill):
        out.append((glyphs.track * (cells - len(fill)), "track"))
    elapsed = meter.elapsed(now)
    if elapsed is None or cells < PACE_MIN_CELLS:
        return out
    chars = [(char, role) for text, role in out for char in text]
    chars[min(cells - 1, int(elapsed * cells))] = (glyphs.pace, "pace")
    return [
        ("".join(char for char, _ in group), role)
        for role, group in groupby(chars, key=lambda item: item[1])
    ]


def status_words(
    state: ProviderStatus, refreshing: bool, glyphs: Glyphs, since: bool
) -> list[Segment]:
    words: list[Segment] = []
    if state.reading and state.error:
        text = "stale"
        if since and state.updated_at is not None:
            text += " since " + clock(state.updated_at)
        words.append((text, "warn"))
    if state.reading and state.reading.cached:
        words.append(("cached", "warn"))
    if refreshing:
        words.append(("refreshing" + glyphs.ellipsis, "dim"))
    return words


def provider_name(key: str, short: bool) -> str:
    provider = PROVIDERS[key]
    return provider.short if short else provider.label


def reading_meters(state: ProviderStatus) -> tuple[Meter, ...]:
    return state.reading.meters if state.reading else ()


# --- Main view -----------------------------------------------------------------
#
# The main view is one line of provider groups, e.g.
#   Claude 5h ██▎░░ 23%  7d █▊░░░ 18%  │  Codex 5h ░░░░░ 0%  7d █████ 50%  │  Go no key (?)
# with an optional detail line underneath (countdowns aligned under each meter,
# status words under each name) and an optional footer.

LOADING_WORD = "loading"
ITEM_GAP = 2  # least spaces between neighbouring items on the detail row


@dataclass(frozen=True)
class Level:
    """One width-degradation step; the main view uses the first that fits."""

    bar: int
    when: bool  # countdowns inline on the meter line (single-row views)
    marker: bool  # the word "limit" (else "!") after a limited meter's percent
    short: bool  # short provider names
    tight: bool  # separators without spaces
    note: int  # 0 error + hint, 1 error, 2 name only, 3 dropped (errors, loading)
    words: bool  # "stale" / "cached"


def levels_for(inline_when: bool) -> list[Level]:
    out = [
        Level(bar, inline_when and bar >= 6, True, bar < 7, False, 0, True)
        for bar in range(12, 5, -1)
    ]
    out += [Level(bar, False, True, True, False, 1, True) for bar in range(6, 2, -1)]
    out += [
        Level(0, False, True, True, False, 1, True),
        Level(0, False, False, True, False, 1, True),
        Level(0, False, False, True, True, 1, True),
        Level(0, False, False, True, True, 2, True),
        Level(0, False, False, True, True, 3, True),
        Level(0, False, False, True, True, 3, False),
    ]
    return out


@dataclass(frozen=True)
class Group:
    key: str
    kind: str  # "meters", "error", "loading" or "empty"
    meters: tuple[Meter, ...]
    stale: bool
    words: str
    refreshing: bool
    error: str


def make_groups(states: dict[str, ProviderStatus], refreshing: set[str]) -> list[Group]:
    groups = []
    for key, state in states.items():
        meters = reading_meters(state)
        if meters:
            kind = "meters"
        elif state.error:
            kind = "error"
        elif state.reading is not None:
            kind = "empty"
        else:
            kind = "loading"
        words = []
        if state.reading and state.error:
            words.append("stale")
        if state.reading and state.reading.cached:
            words.append("cached")
        groups.append(
            Group(
                key,
                kind,
                meters,
                bool(words),
                " ".join(words),
                key in refreshing,
                state.error_short or "error",
            )
        )
    return groups


@dataclass(frozen=True)
class Context:
    height: int
    now: float
    glyphs: Glyphs
    thresholds: Thresholds


@dataclass
class Row:
    line: Line
    names: dict[int, int]
    labels: dict[tuple[int, int], int]


def meter_cell(meter: Meter, level: Level, ctx: Context) -> Line:
    glyphs = ctx.glyphs
    cell: Line = [(compact_window(meter.window), "text")]
    if level.bar:
        cell.append((" ", "text"))
        cell.extend(bar_segments(meter, level.bar, glyphs, ctx.thresholds, ctx.now))
    role = "limit" if meter.limited else severity(meter, ctx.thresholds)
    if meter.limited and not level.marker:
        cell.append((" " + percent_text(meter) + LIMIT_MARK, role))
    else:
        cell.append((" " + percent_text(meter), role))
        if meter.limited:
            cell.append((" " + LIMIT_WORD, "limit"))
    if level.when:
        text = trunc(when_text(meter, ctx.now), WHEN_CAP, glyphs)
        if text:
            cell.append(("  " + text, "dim"))
    return cell


def assemble(
    groups: list[Group],
    level: Level,
    hidden: frozenset[tuple[int, int]],
    ctx: Context,
) -> Row:
    """Build the meter line for a level, recording where each name and label sits.

    Gaps are fixed: two spaces between meters and one space either side of a
    separator (none at the tight levels).
    """
    glyphs = ctx.glyphs
    row = Row([], {}, {})
    x = 0

    def put(text: str, role: str = "text") -> None:
        nonlocal x
        if text:
            row.line.append((text, role))
            x += len(text)

    separator = glyphs.sep if level.tight else f" {glyphs.sep} "
    inline_words = ctx.height == 1 and level.words
    for index, group in enumerate(groups):
        visible = [
            (mi, meter)
            for mi, meter in enumerate(group.meters)
            if (index, mi) not in hidden
        ]
        if group.kind == "meters" and not visible:
            continue
        if group.kind != "meters" and level.note >= 3:
            continue
        if row.line:
            put(separator, "dim")
        row.names[index] = x
        name = provider_name(group.key, level.short)
        if group.kind == "meters":
            role = "warn" if group.stale else "title"
            if inline_words and group.words:
                put(name, role)
                put(" " + group.words, "warn")
            elif level.words and group.words:
                put(name.ljust(len(group.words) + 1), role)
            else:
                put(name, role)
            for position, (mi, meter) in enumerate(visible):
                if position:
                    put(" " if level.tight else "  ")
                else:
                    put(" ")
                row.labels[(index, mi)] = x
                for text, cell_role in meter_cell(meter, level, ctx):
                    put(text, cell_role)
        elif group.kind == "error":
            if level.note >= 2:
                put(name, "error")
            else:
                put(name, "title")
                put(" " + group.error, "error")
                if level.note == 0:
                    put(" (?)", "dim")
        else:
            put(name, "dim")
            if level.note <= 1:
                if group.kind == "empty":
                    put(" no limits", "dim")
                elif inline_words:
                    put(" " + LOADING_WORD + glyphs.ellipsis, "dim")
    return row


def hide_order(groups: list[Group]) -> list[tuple[int, int]]:
    """Meters from the first to hide to the last: unlimited and least used first."""
    flat = [
        (gi, mi, meter)
        for gi, group in enumerate(groups)
        for mi, meter in enumerate(group.meters)
    ]
    flat.sort(key=lambda t: (t[2].limited, t[2].percent, -t[0], -t[1]))
    return [(gi, mi) for gi, mi, _ in flat]


def hidden_marker(count: int, line: Line) -> Segment:
    return ((" " if line else "") + f"+{count}", "dim")


def with_hidden_count(row: Row, count: int) -> Row:
    if count:
        row.line.append(hidden_marker(count, row.line))
    return row


def strip_fallback(
    groups: list[Group],
    order: list[tuple[int, int]],
    width: int,
    glyphs: Glyphs,
    thresholds: Thresholds,
) -> Line:
    """Keep only the most severe meter, losing the label, name and count in turn."""
    gi, mi = order[-1]
    group = groups[gi]
    worst = group.meters[mi]
    mark = LIMIT_MARK if worst.limited else ""
    percent: Segment = (
        percent_text(worst) + mark,
        "limit" if worst.limited else severity(worst, thresholds),
    )
    more: Line = [(f" +{len(order) - 1}", "dim")] if len(order) > 1 else []
    name: Segment = (
        provider_name(group.key, True),
        "warn" if group.stale else "title",
    )
    for candidate in (
        [name, (" ", "text"), percent, *more],
        [percent, *more],
        [percent],
        [(f"+{len(order)}", "dim")],
    ):
        if seg_len(candidate) <= width:
            return candidate
    return clip_line([(f"+{len(order)}", "dim")], width, glyphs)


def finish_row(
    groups: list[Group],
    level: Level,
    hidden: frozenset[tuple[int, int]],
    ctx: Context,
    width: int,
    refreshing: bool,
) -> tuple[Row, str | None]:
    """Build the meter line; return a trailing word when there is room for one."""
    row = assemble(groups, level, hidden, ctx)
    count = len(hidden)
    used = seg_len(row.line) + (len(f" +{count}") if count else 0)
    word = None
    if ctx.height == 1 and refreshing:
        text = "refreshing" + ctx.glyphs.ellipsis
        if width - used >= len(text) + 2:
            word = text
    return with_hidden_count(row, count), word


def detail_row(
    groups: list[Group],
    row: Row,
    level: Level | None,
    ctx: Context,
    width: int,
    refreshing: bool,
    hint: bool,
) -> Line:
    """Place countdowns under their meters and status words under their names."""
    glyphs = ctx.glyphs
    spans: list[tuple[int, int, str, str]] = []

    def place(x: int, text: str, role: str) -> bool:
        end = x + len(text)
        if not text or x < 0 or end > width:
            return False
        if any(x < pe + ITEM_GAP and ps < end + ITEM_GAP for ps, pe, _, _ in spans):
            return False
        spans.append((x, end, text, role))
        return True

    if level is not None and level.words:
        for index, x in row.names.items():
            if groups[index].words:
                place(x, groups[index].words, "warn")
    # Most-used meters claim room first. Every countdown takes the same form:
    # spaced ("4h 45m") when all of them fit that way, else compact ("4h45m"),
    # and only then are the ones that still collide dropped.
    ranked = sorted(
        row.labels.items(),
        key=lambda item: -groups[item[0][0]].meters[item[0][1]].percent,
    )
    base = list(spans)

    def place_countdowns(compact: bool) -> bool:
        spans[:] = base
        complete = True
        for (gi, mi), x in ranked:
            meter = groups[gi].meters[mi]
            text = trunc(when_text(meter, ctx.now), WHEN_CAP, glyphs)
            if compact and meter.resets_at is not None:
                text = text.replace(" ", "")
            if not place(x, text, "dim") and meter.resets_at is not None:
                complete = False
        return complete

    if not place_countdowns(False):
        place_countdowns(True)
    shown = False
    for index, x in row.names.items():
        group = groups[index]
        word = None
        if group.kind == "loading":
            word = LOADING_WORD + glyphs.ellipsis
        elif group.refreshing:
            word = "refreshing" + glyphs.ellipsis
        if word is None:
            continue
        start = x
        if level is not None and level.words and group.words:
            start += len(group.words) + 2
        if (
            place(start, word, "dim")
            and group.refreshing
            or group.kind == "loading"
            and group.refreshing
        ):
            shown = True
    if ctx.height == 2:
        spinner = "refreshing" + glyphs.ellipsis
        options = []
        if refreshing and not shown:
            options.append(spinner + "  ? details")
            options.append(spinner)
        if hint:
            options.append("? details")
        for text in options:
            if place(width - len(text), text, "dim"):
                break
    line: Line = []
    x = 0
    for start, end, text, role in sorted(spans):
        line.append((" " * (start - x), "text"))
        line.append((text, role))
        x = end
    return line


def failed_line(groups: list[Group], width: int, glyphs: Glyphs) -> Line:
    """Return the line for when every provider failed and none has a reading."""

    def reasons(tight: bool) -> Line:
        separator = glyphs.sep if tight else f" {glyphs.sep} "
        line: Line = []
        for group in groups:
            if line:
                line.append((separator, "dim"))
            line += [
                (provider_name(group.key, True), "title"),
                (" " + group.error, "error"),
            ]
        return line

    title: Segment = ("Usage unavailable", "error")
    hint: Segment = ("  press ? for details", "dim")
    options: list[Line] = [
        [title, (": ", "text"), *reasons(False), hint],
        [title, (": ", "text"), *reasons(False)],
        [title, (": ", "text"), *reasons(True)],
        [title, (" (?)", "dim")],
        [("Unavailable ?", "error")],
        [("!", "error")],
    ]
    for option in options:
        if seg_len(option) <= width:
            return option
    return []


def loading_line(width: int, glyphs: Glyphs) -> Line:
    ellipsis = glyphs.ellipsis
    for text in (f"Loading usage{ellipsis}", f"Loading{ellipsis}", ellipsis):
        if len(text) <= width:
            return [(text, "dim")]
    return clip_line([(ellipsis, "dim")], width, glyphs)


def main_lines(
    groups: list[Group],
    refreshing: bool,
    width: int,
    height: int,
    now: float,
    glyphs: Glyphs,
    thresholds: Thresholds,
) -> tuple[Line, Line]:
    """Return the meter line and the detail line for a width."""
    kinds = {group.kind for group in groups}
    if kinds <= {"loading"}:
        return loading_line(width, glyphs), []
    if kinds == {"error"}:
        return failed_line(groups, width, glyphs), []
    ctx = Context(height, now, glyphs, thresholds)
    order = hide_order(groups)
    steps = levels_for(height == 1)
    none: frozenset[tuple[int, int]] = frozenset()
    candidates = [(level, none) for level in steps]
    candidates += [
        (steps[-1], frozenset(order[:count])) for count in range(1, len(order))
    ]
    for level, hidden in candidates:
        probe = assemble(groups, level, hidden, ctx)
        used = seg_len(probe.line) + (len(f" +{len(hidden)}") if hidden else 0)
        if not probe.line or used > width:
            continue
        row, word = finish_row(groups, level, hidden, ctx, width, refreshing)
        line = row.line
        if word:
            line = [*line, ("  ", "text"), (word, "dim")]
        detail: Line = []
        if height >= 2:
            detail = detail_row(
                groups, row, level, ctx, width, refreshing, hint=height == 2
            )
        return line, detail
    if order:
        line = strip_fallback(groups, order, width, glyphs, thresholds)
        empty = Row([], {}, {})
        detail = []
        if height == 2:
            detail = detail_row(groups, empty, None, ctx, width, refreshing, True)
        return line, detail
    if "error" in kinds:
        return failed_line(groups, width, glyphs), []
    return loading_line(width, glyphs), []


def key_hint(keys: list[tuple[str, str]], short: bool) -> Line:
    line: Line = []
    for index, (key, label) in enumerate(keys):
        if index:
            line.append((" " if short else "  ", "text"))
        line.append((key, "key"))
        if not short:
            line.append((" " + label, "dim"))
    return line


def render_footer(
    states: dict[str, ProviderStatus],
    refreshing: set[str],
    width: int,
    glyphs: Glyphs,
) -> Line:
    keys = [("r", "refresh"), ("?", "details"), ("q", "quit")]
    right: Line = []
    if refreshing:
        right = [("refreshing" + glyphs.ellipsis, "dim")]
    else:
        stamps = [s.updated_at for s in states.values() if s.updated_at is not None]
        if stamps:
            right = [("updated " + clock(max(stamps)), "dim")]
    full, short = key_hint(keys, False), key_hint(keys, True)
    for left, tail in ((full, right), (full, []), (short, right), (short, [])):
        gap = width - seg_len(left) - seg_len(tail)
        if tail and gap < 2:
            continue
        if gap >= 0:
            return left + ([(" " * gap, "text"), *tail] if tail else [])
    return []


def render_dashboard(
    states: dict[str, ProviderStatus],
    refreshing: set[str],
    width: int,
    height: int,
    now: float,
    glyphs: Glyphs,
    thresholds: Thresholds,
) -> list[Line]:
    """Return at most three lines, each at most width characters long.

    Row 1 holds every provider side by side. Row 2 (height 2 and up) carries
    countdowns and status words under it, and row 3 (height 3 and up) the key
    hints. Row 1 never depends on whether a refresh is running.
    """
    if width <= 0 or height <= 0:
        return []
    groups = make_groups(states, refreshing)
    line, detail = main_lines(
        groups, bool(refreshing), width, height, now, glyphs, thresholds
    )
    lines = [line]
    if height >= 2:
        lines.append(detail)
    if height >= 3:
        lines.append(render_footer(states, refreshing, width, glyphs))
    return finish(lines, width, glyphs)


def entry_lines(
    term: str, role: str, text: str, text_role: str, width: int
) -> list[Line]:
    """Return a legend entry: inline when there is room, stacked when not."""
    term_width = 12
    if width - 2 - term_width >= 20:
        wrapped = textwrap.wrap(text, width - 2 - term_width) or [""]
        lines: list[Line] = [
            [("  ", "text"), (term.ljust(term_width), role), (wrapped[0], text_role)]
        ]
        lines += [[(" " * (2 + term_width) + part, text_role)] for part in wrapped[1:]]
        return lines
    wrapped = textwrap.wrap(text, max(1, width - 4)) or [""]
    return [[("  ", "text"), (term, role)]] + [
        [("    ", "text"), (part, text_role)] for part in wrapped
    ]


def detail_meter_line(
    meter: Meter,
    label_width: int,
    cells: int,
    glyphs: Glyphs,
    thresholds: Thresholds,
    now: float,
) -> Line:
    line: Line = [
        ("  ", "text"),
        (trunc(meter.window, label_width, glyphs).ljust(label_width), "text"),
    ]
    if cells:
        line += [("  ", "text"), *bar_segments(meter, cells, glyphs, thresholds, now)]
    line.append(("  " + percent_text(meter).rjust(4), severity(meter, thresholds)))
    if meter.limited:
        line.append(("  limit reached", "limit"))
    return line


def detail_block(
    key: str,
    state: ProviderStatus,
    refreshing: bool,
    width: int,
    now: float,
    glyphs: Glyphs,
    thresholds: Thresholds,
) -> list[Line]:
    head: Line = [(PROVIDERS[key].label, "title")]
    for word in status_words(state, refreshing, glyphs, since=False):
        head += [("  ", "text"), word]
    lines: list[Line] = [head]
    if state.updated_at is not None:
        ago = format_countdown(now - state.updated_at)
        ago = "<1m" if ago == "now" else ago
        text = f"updated {clock(state.updated_at)} ({ago} ago)"
        if seg_len(head) + 2 + len(text) <= width:
            head += [("  ", "text"), (text, "dim")]
        else:
            lines.append([("  ", "text"), (text, "dim")])

    meters = reading_meters(state)
    label_width = min(
        max((len(m.window) for m in meters), default=0), max(4, width // 3)
    )
    whens: list[str] = []
    for meter in meters:
        when = ""
        if meter.resets_at is not None:
            ahead = meter.resets_at - now
            when = "resets " + (
                "now"
                if ahead <= 0
                else f"in {format_countdown(ahead)} {glyphs.dot} "
                + format_reset_clock(meter.resets_at, now)
            )
            elapsed = meter.elapsed(now)
            if elapsed is not None:
                when += f" {glyphs.dot} {int(elapsed * 100 + 0.5)}% elapsed"
        elif meter.reset_text:
            when = f"resets {meter.reset_text}"

        whens.append(when)

    def fits(cells: int, inline: bool) -> bool:
        return all(
            seg_len(
                detail_meter_line(meter, label_width, cells, glyphs, thresholds, now)
            )
            + (2 + len(when) if inline and when else 0)
            <= width
            for meter, when in zip(meters, whens)
        )

    options = [(16, True), (10, True), (16, False), (6, True), (0, True)]
    cells, inline = next(((c, i) for c, i in options if fits(c, i)), (0, False))
    for meter, when in zip(meters, whens):
        line = detail_meter_line(meter, label_width, cells, glyphs, thresholds, now)
        if when and inline:
            lines.append([*line, ("  ", "text"), (when, "dim")])
        else:
            lines.append(line)
            if when:
                lines.append([("    ", "text"), (when, "dim")])

    if state.error:
        message = state.error
        if state.reading:
            message = "Last refresh failed: " + message
        lines += [
            [("  ", "text"), (part, "error")]
            for part in textwrap.wrap(message, max(1, width - 2)) or [""]
        ]
    elif not meters:
        text = "loading" + glyphs.ellipsis if refreshing else "no data yet"
        lines.append([("  ", "text"), (text, "dim")])
    return lines


def legend_lines(width: int, glyphs: Glyphs, thresholds: Thresholds) -> list[Line]:
    arrows = "↑↓" if glyphs.unicode else "Up/Down"
    lines: list[Line] = [[("Colors", "title")]]
    warn, critical = f"{thresholds.warn:g}", f"{thresholds.critical:g}"
    lines += entry_lines("green", "ok", f"under {warn}% used", "dim", width)
    lines += entry_lines(
        "yellow", "warn", f"{warn}% up to {critical}% used", "dim", width
    )
    lines += entry_lines(
        "red",
        "crit",
        f"{critical}% or more used, or the limit was reached",
        "dim",
        width,
    )
    lines += [[], [("Status", "title")]]
    lines += entry_lines(
        "stale",
        "warn",
        "the last refresh failed; showing the previous reading",
        "dim",
        width,
    )
    lines += entry_lines(
        "cached", "warn", "the provider returned its last-known usage", "dim", width
    )
    lines += entry_lines(
        "limit",
        "limit",
        "the limit was reached; shown as ! after the percent when space is short",
        "dim",
        width,
    )
    lines += entry_lines(
        glyphs.pace if glyphs.unicode else "pace",
        "pace",
        "how far into the window you are",
        "dim",
        width,
    )
    lines += [[], [("Keys", "title")]]
    lines.append(
        [("  ", "text")]
        + key_hint(
            [("r", "refresh"), ("?", "back"), ("q", "quit"), (arrows, "scroll")], False
        )
    )
    lines.append(
        [("  ", "text")]
        + key_hint(
            [("Esc", "back"), ("PgUp/PgDn", "page"), ("Home/End", "jump")], False
        )
    )
    return lines


def render_details(
    states: dict[str, ProviderStatus],
    refreshing: set[str],
    width: int,
    now: float,
    glyphs: Glyphs,
    thresholds: Thresholds,
    legend: bool = True,
) -> list[Line]:
    """Return the full-length details view; the caller scrolls it."""
    width = max(1, width)
    lines: list[Line] = []
    for index, (key, state) in enumerate(states.items()):
        if index:
            lines.append([])
        lines += detail_block(
            key, state, key in refreshing, width, now, glyphs, thresholds
        )
    if legend:
        lines += [[], *legend_lines(width, glyphs, thresholds)]
    return finish(lines, width, glyphs)


def once_text(
    states: dict[str, ProviderStatus],
    width: int,
    now: float,
    glyphs: Glyphs,
    thresholds: Thresholds,
) -> str:
    lines = render_details(states, set(), width, now, glyphs, thresholds, legend=False)
    return "\n".join(plain_text(line).rstrip() for line in lines)
