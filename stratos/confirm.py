"""Human-in-the-loop gate: yes/no confirmations and free-form questions via voice, HUD or console."""
from __future__ import annotations

import re
import threading

YES_FIRST = {"yes", "yeah", "yep", "yup", "confirm", "approve", "proceed", "sure", "okay", "ok", "y", "go"}
NO_FIRST = {"no", "nope", "nah", "cancel", "stop", "deny", "abort", "n", "dont", "don't"}


def parse_yes_no(text: str):
    t = re.sub(r"[^a-z' ]", "", text.lower()).strip()
    if not t:
        return None
    first = t.split()[0]
    if t in {"never mind", "nevermind", "do not", "hold on"} or first in NO_FIRST:
        return False
    if first in YES_FIRST or t in {"do it", "go ahead"}:
        return True
    return None


class InteractionGate:
    def __init__(self, ui, speaker, timeout: float = 30):
        self.ui = ui
        self.speaker = speaker
        self.timeout = float(timeout)
        self._lock = threading.Lock()
        self._ev: threading.Event | None = None
        self._kind: str | None = None
        self._value = None

    @property
    def pending(self) -> bool:
        return self._kind is not None

    # ---- called by the agent thread -----------------------------------
    def confirm(self, prompt: str) -> bool:
        return self._wait("confirm", prompt, prompt + " Say yes or no.") is True

    def ask(self, question: str):
        v = self._wait("answer", question, question)
        return v if isinstance(v, str) else None

    def _wait(self, kind: str, prompt: str, spoken: str):
        with self._lock:
            ev = threading.Event()
            self._ev, self._value, self._kind = ev, None, kind
        if kind == "confirm":
            self.ui.confirm_show(prompt)
        else:
            self.ui.log("? " + prompt)
        self.speaker.say(spoken)
        ok = ev.wait(self.timeout if kind == "confirm" else self.timeout * 2)
        with self._lock:
            value = self._value if ok else None
            self._kind = None
        self.ui.confirm_hide()
        return value

    # ---- called by HUD buttons / controller ----------------------------
    def resolve(self, value) -> None:
        with self._lock:
            if self._kind is None or self._ev is None:
                return
            self._value = value
            self._ev.set()

    def offer(self, text: str) -> bool:
        """Offer an utterance to a pending prompt. Returns True if it was consumed."""
        kind = self._kind
        if kind is None:
            return False
        if kind == "confirm":
            yn = parse_yes_no(text)
            if yn is None:
                self.speaker.say("Please say yes or no.")
            else:
                self.resolve(yn)
            return True
        self.resolve(text)
        return True

    def cancel(self) -> None:
        if self._kind == "confirm":
            self.resolve(False)
        elif self._kind == "answer":
            self.resolve(None)
