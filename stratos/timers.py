"""Ambient desktop timers, focus sprints, and spoken reminders."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

_UNIT_MULT = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
}

_TIMER_RE = re.compile(
    r"^(?:set\s+(?:a\s+)?)?timer\s+(?:for\s+)?(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)"
    r"(?:\s+(?:to|for|named?)\s+(.+))?$",
    re.I,
)
_REMIND_RE = re.compile(
    r"^remind\s+me\s+in\s+(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)"
    r"(?:\s+to\s+(.+))?$",
    re.I,
)
_FOCUS_RE = re.compile(
    r"^(?:start\s+)?(?:focus(?:\s+mode)?|pomodoro)(?:\s+(?:for\s+)?(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes))?$",
    re.I,
)
_CANCEL_RE = re.compile(r"^(?:cancel|stop|clear)\s+(?:all\s+)?timers?$", re.I)
_LIST_RE = re.compile(r"^(?:list\s+|show\s+)?timers?$", re.I)


@dataclass
class ActiveTimer:
    tid: int
    label: str
    due: float
    handle: threading.Timer


class TimerManager:
    def __init__(self, ui=None, speaker=None, overlay=None):
        self.ui = ui
        self.speaker = speaker
        self.overlay = overlay
        self._lock = threading.Lock()
        self._next_id = 1
        self._timers: dict[int, ActiveTimer] = {}

    def start_timer(self, seconds: float, label: str = "Timer") -> ActiveTimer:
        seconds = max(1.0, min(float(seconds), 12 * 3600))
        label = (label or "Timer").strip()[:80]
        with self._lock:
            tid = self._next_id
            self._next_id += 1
            t = threading.Timer(seconds, self._fire, args=(tid,))
            t.daemon = True
            entry = ActiveTimer(tid=tid, label=label, due=time.time() + seconds, handle=t)
            self._timers[tid] = entry
            t.start()
        return entry

    def _fire(self, tid: int) -> None:
        with self._lock:
            entry = self._timers.pop(tid, None)
        if not entry:
            return
        msg = f"Timer done: {entry.label}"
        if self.ui:
            self.ui.log(msg)
        if self.overlay:
            self.overlay.card(40, 76, msg, color="#f59e0b", duration=8.0)
        if self.speaker:
            self.speaker.say(msg)

    def cancel_all(self) -> int:
        with self._lock:
            count = len(self._timers)
            for entry in self._timers.values():
                entry.handle.cancel()
            self._timers.clear()
        return count

    def active(self) -> list[tuple[int, str, int]]:
        now = time.time()
        with self._lock:
            return [(e.tid, e.label, max(0, int(round(e.due - now)))) for e in self._timers.values()]

    def handle_command(self, text: str) -> tuple[str, str] | None:
        """Handle timer / reminder commands locally. Returns (log_msg, spoken_msg) or None."""
        t = (text or "").strip()
        if _CANCEL_RE.match(t):
            n = self.cancel_all()
            msg = f"Cancelled {n} timer(s)." if n else "No active timers."
            return msg, msg

        if _LIST_RE.match(t):
            items = self.active()
            if not items:
                return "No active timers.", "You have no active timers."
            parts = [f"{lbl} ({rem // 60}m {rem % 60}s left)" for _, lbl, rem in items]
            return "Active timers: " + ", ".join(parts), f"{len(items)} active timer(s)."

        if m := (_TIMER_RE.match(t) or _REMIND_RE.match(t)):
            qty = float(m.group(1))
            unit = m.group(2).lower()
            label = (m.group(3) or "Timer").strip()
            secs = qty * _UNIT_MULT[unit]
            entry = self.start_timer(secs, label)
            msg = f"Timer #{entry.tid} set for {qty:g} {unit}: {entry.label}"
            return msg, f"Timer set for {qty:g} {unit}."

        if m := _FOCUS_RE.match(t):
            qty = float(m.group(1)) if m.group(1) else 25.0
            unit = m.group(2).lower() if m.group(2) else "minutes"
            secs = qty * _UNIT_MULT[unit]
            entry = self.start_timer(secs, "Focus sprint")
            msg = f"Focus sprint #{entry.tid} started ({qty:g} {unit})."
            return msg, f"Focus mode started for {qty:g} {unit}."

        return None
