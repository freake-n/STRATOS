"""Routes every utterance: pending prompt? stop word? otherwise a new goal (barge-in supported)."""
from __future__ import annotations

import queue
import re
import threading

STOP_WORDS = {
    "stop", "cancel", "abort", "halt", "freeze", "stop it", "stop now",
    "never mind", "nevermind", "stop that", "cancel that",
}
_POLITE_STOP = re.compile(r"^(?:hey\s+(?:stratos|jarvis)|please|ok|okay)\s+|(?:\s+please)+$", re.I)


def is_stop(text: str) -> bool:
    s = re.sub(r"[^a-z ]", "", (text or "").lower()).strip()
    s = _POLITE_STOP.sub("", s).strip()
    if s in STOP_WORDS:
        return True
    parts = s.split()
    return len(parts) in (2, 3) and len(set(parts)) == 1 and parts[0] in STOP_WORDS


def apply_wake_word(text: str, wake: str):
    """Return the command after the wake word, or None if the wake word is required but absent."""
    if not wake:
        return text
    i = text.lower().find(wake.lower())
    if i == -1:
        return None
    return text[i + len(wake):].strip(" ,.!") or None


class Controller:
    def __init__(self, agent, gate, ui, speaker):
        self.agent, self.gate, self.ui, self.speaker = agent, gate, ui, speaker
        self.q: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def submit(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.ui.heard(text)
        if self.gate.offer(text):
            return
        if is_stop(text):
            self.stop()
            return
        self.agent.interrupt()      # barge-in: a new command replaces the running one
        self.q.put(text)

    def stop(self) -> None:
        self.agent.interrupt()
        self.speaker.stop()
        self.gate.cancel()
        self.ui.status("Stopped")

    def _worker(self) -> None:
        while True:
            goal = self.q.get()
            while not self.q.empty():        # only the newest command matters
                goal = self.q.get_nowait()
            try:
                res = self.agent.run(goal)
                self.ui.log(f"{res.status}: {res.summary}")
            except Exception as e:  # noqa: BLE001
                self.ui.log(f"error: {type(e).__name__}: {e}")
                self.ui.status("Idle")
