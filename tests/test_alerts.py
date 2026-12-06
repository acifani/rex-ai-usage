from __future__ import annotations

import base64
import io

from rex_ai_usage.alerts import (
    Alert,
    AlertMonitor,
    AlertState,
    Level,
    crossings,
    report_sequence,
    summary,
)
from rex_ai_usage.config import Thresholds
from rex_ai_usage.dashboard import ProviderStatus
from tests.helpers import failed, meter, status

T = Thresholds(warn=75, critical=90)


def run(state, provider, st, thresholds=T):
    return crossings(state, provider, st, thresholds)


def baselined(provider="claude", **levels):
    """A state where the provider is baselined with the given window levels."""
    return AlertState(
        {(provider, window): level for window, level in levels.items()},
        frozenset({provider}),
    )


def levels(*steps, provider="claude", window="Weekly", thresholds=T):
    """Feed percents in order; return the alert levels raised at each step."""
    state = AlertState()
    raised = []
    for percent in steps:
        state, alerts = run(state, provider, status(meter(window, percent)), thresholds)
        raised.append([a.level for a in alerts])
    return raised


def test_first_reading_is_silent_but_sets_baseline():
    for percent, limited, level in [
        (80, False, Level.WARN),
        (95, False, Level.CRITICAL),
        (100, True, Level.LIMIT),
    ]:
        state, alerts = run(
            AlertState(), "go", status(meter("5-hour", percent, limited=limited))
        )
        assert alerts == []
        assert state == baselined("go", **{"5-hour": level})


def test_climb_after_baseline_alerts_once_per_level():
    assert levels(80, 95, 95, 99) == [[], [Level.CRITICAL], [], []]
    state, alerts = run(
        baselined("go", **{"5-hour": Level.CRITICAL}),
        "go",
        status(meter("5-hour", 100, limited=True)),
    )
    assert [a.level for a in alerts] == [Level.LIMIT]
    assert state.levels == {("go", "5-hour"): Level.LIMIT}


def test_ok_to_warn_to_critical():
    assert levels(10, 80, 95) == [[], [Level.WARN], [Level.CRITICAL]]


def test_limited_flag_below_100_percent_is_a_limit():
    _, alerts = run(
        baselined("go", **{"5-hour": Level.OK}),
        "go",
        status(meter("5-hour", 40, limited=True)),
    )
    assert [a.level for a in alerts] == [Level.LIMIT]


def test_repeats_at_same_level_are_silent():
    assert levels(80, 81, 85, 80) == [[], [], [], []]


def test_drop_then_rise_alerts_again():
    assert levels(80, 10, 80) == [[], [], [Level.WARN]]


def test_drop_from_critical_to_warn_rearms_critical():
    assert levels(95, 80, 95) == [[], [], [Level.CRITICAL]]


def test_window_reset_rearms():
    assert levels(100, 0, 100) == [[], [], [Level.LIMIT]]


def test_new_meter_after_baseline_alerts_when_at_warn():
    state = baselined(Weekly=Level.OK)
    state, alerts = run(
        state, "claude", status(meter("Weekly", 5), meter("Session", 92))
    )
    assert [(a.window, a.level) for a in alerts] == [("Session", Level.CRITICAL)]
    _, alerts = run(state, "claude", status(meter("Weekly", 5), meter("Extra", 5)))
    assert alerts == []


def test_stale_or_cached_first_replies_do_not_baseline():
    state = AlertState()
    for st in (
        status(meter("Weekly", 99), error="boom"),
        status(meter("Weekly", 99), cached=True),
        failed(),
        ProviderStatus(),
    ):
        state, alerts = run(state, "claude", st)
        assert alerts == [] and state == AlertState()
    state, alerts = run(state, "claude", status(meter("Weekly", 99)))
    assert alerts == [] and state.baselined == {"claude"}
    _, alerts = run(state, "claude", status(meter("Weekly", 100, limited=True)))
    assert [a.level for a in alerts] == [Level.LIMIT]


def test_error_status_is_ignored_and_state_kept():
    armed = baselined(Weekly=Level.OK)
    stale = status(meter("Weekly", 99), error="boom")
    new, alerts = run(armed, "claude", stale)
    assert alerts == [] and new == armed


def test_failed_without_reading_is_ignored():
    armed = baselined(Weekly=Level.WARN)
    new, alerts = run(armed, "claude", failed())
    assert alerts == [] and new == armed


def test_no_reading_is_ignored():
    armed = baselined(Weekly=Level.WARN)
    new, alerts = run(armed, "claude", ProviderStatus())
    assert alerts == [] and new == armed


def test_cached_reading_is_ignored():
    armed = baselined(Weekly=Level.OK)
    new, alerts = run(armed, "claude", status(meter("Weekly", 99), cached=True))
    assert alerts == [] and new == armed


def test_custom_thresholds():
    custom = Thresholds(warn=50, critical=60)
    assert levels(49, 50, 60, thresholds=custom) == [
        [],
        [Level.WARN],
        [Level.CRITICAL],
    ]


def test_thresholds_are_inclusive():
    assert levels(74, 75, 90) == [[], [Level.WARN], [Level.CRITICAL]]


def test_disappearing_meter_is_forgotten_and_alerts_on_return():
    both = status(meter("5-hour", 80), meter("Weekly", 80))
    armed, _ = run(AlertState(), "codex", both)
    armed, alerts = run(armed, "codex", status(meter("Weekly", 80)))
    assert alerts == [] and set(armed.levels) == {("codex", "Weekly")}
    armed, alerts = run(armed, "codex", both)
    assert [a.window for a in alerts] == ["5-hour"]


def test_providers_are_independent():
    state, alerts = run(AlertState(), "claude", status(meter("Weekly", 80)))
    assert alerts == [] and state.baselined == {"claude"}
    state, alerts = run(state, "codex", status(meter("Weekly", 80)))
    assert alerts == [] and state.baselined == {"claude", "codex"}
    state, alerts = run(state, "claude", status(meter("Weekly", 95)))
    assert [(a.provider, a.level) for a in alerts] == [("Claude", Level.CRITICAL)]
    assert set(state.levels) == {("claude", "Weekly"), ("codex", "Weekly")}


def test_input_state_is_not_mutated():
    state = baselined(Weekly=Level.OK)
    run(state, "claude", status(meter("Weekly", 99)))
    assert state == baselined(Weekly=Level.OK)


def test_messages():
    assert Alert("Claude", "Weekly", 92, Level.CRITICAL).message() == (
        "Claude Weekly at 92% used (critical)"
    )
    assert Alert("Codex", "5-hour", 76.5, Level.WARN).message() == (
        "Codex 5-hour at 76.5% used (warn)"
    )
    assert Alert("OpenCode Go", "5-hour", 100, Level.LIMIT).message() == (
        "OpenCode Go 5-hour limit reached"
    )


def test_exact_bytes_for_known_message():
    alert = Alert("Claude", "Weekly", 92, Level.CRITICAL)
    encoded = "Q2xhdWRlIFdlZWtseSBhdCA5MiUgdXNlZCAoY3JpdGljYWwp"
    assert base64.b64decode(encoded) == b"Claude Weekly at 92% used (critical)"
    assert report_sequence([alert], bell=False) == (
        f"\x1b]7501;state=done:app=rex-ai-usage:msg={encoded}\x1b\\"
    )


def test_bell_follows_config():
    alert = Alert("Claude", "Weekly", 80, Level.WARN)
    assert report_sequence([alert], bell=True).endswith("\x1b\\\a")
    assert "\a" not in report_sequence([alert], bell=False)


def test_no_alerts_emit_nothing():
    assert report_sequence([], bell=True) == ""


def test_summary_picks_most_severe_and_counts():
    alerts = [
        Alert("Claude", "Weekly", 80, Level.WARN),
        Alert("Go", "5-hour", 100, Level.LIMIT),
        Alert("Codex", "5-hour", 95, Level.CRITICAL),
    ]
    assert summary(alerts) == "3 usage alerts: Go 5-hour limit reached"


def test_message_is_safe_for_the_protocol():
    nasty = Alert("Cl\x1b]aude\n", "W\xe9ekly:;", 80, Level.WARN)
    sequence = report_sequence([nasty] * 50, bell=False)
    assert len(sequence) < 4096
    body = sequence[len("\x1b]7501;") : -len("\x1b\\")]
    pairs = dict(pair.split("=", 1) for pair in body.split(":"))
    assert set(pairs) == {"state", "app", "msg"}
    assert all(c.isalnum() or c in "_.,+/=-" for c in pairs["msg"])
    decoded = base64.b64decode(pairs["msg"]).decode()
    assert decoded.isascii() and decoded.isprintable()
    assert len(decoded) <= 120


def test_monitor_first_observe_is_silent_then_climb_writes_one_report():
    out = io.StringIO()
    monitor = AlertMonitor(T, bell=True, stream=out)
    monitor.observe("claude", status(meter("Weekly", 80), meter("Session", 80)))
    assert out.getvalue() == ""
    monitor.observe("claude", status(meter("Weekly", 95), meter("Session", 95)))
    written = out.getvalue()
    assert written.count("\x1b]7501;") == 1 and written.count("\a") == 1
    monitor.observe("claude", status(meter("Weekly", 95), meter("Session", 95)))
    assert out.getvalue() == written


def test_monitor_ignores_stale_data():
    out = io.StringIO()
    monitor = AlertMonitor(T, bell=True, stream=out)
    monitor.observe("claude", status(meter("Weekly", 99), error="boom"))
    monitor.observe("claude", status(meter("Weekly", 99), cached=True))
    monitor.observe("claude", status(meter("Weekly", 99)))
    assert out.getvalue() == ""


def test_monitor_never_raises():
    class Broken(io.StringIO):
        def write(self, text):
            raise OSError("closed")

    monitor = AlertMonitor(T, bell=True, stream=Broken())
    monitor.observe("claude", status(meter("Weekly", 50)))
    monitor.observe("claude", status(meter("Weekly", 99)))
    monitor.observe("unknown", ProviderStatus())
    monitor.observe("claude", None)  # ty: ignore[invalid-argument-type]
    # The failed write was still recorded, so it is not retried.
    assert monitor.state.levels[("claude", "Weekly")] is Level.CRITICAL
