import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stratos.actions import Result  # noqa: E402
from stratos.agent import Agent  # noqa: E402
from stratos.config import load_config  # noqa: E402
from stratos.safety import SafetyPolicy  # noqa: E402
from stratos.screen import Frame  # noqa: E402


class FakeScreen:
    def __init__(self, vary=False):
        self.n, self.vary = 0, vary
        self.mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    def settled(self):
        self.n += 1
        v = float(self.n * 10) if self.vary else 0.0
        return Frame(b"jpeg", 100, 100, np.full((36, 64), v, dtype=np.float32))


class FakeLLM:
    """scripts: list of replies; each reply is a list of text chunks. Last one repeats."""

    def __init__(self, scripts):
        self.scripts, self.calls = list(scripts), []

    def stream(self, messages):
        self.calls.append(messages)
        script = self.scripts.pop(0) if len(self.scripts) > 1 else self.scripts[0]
        for chunk in script:
            yield chunk


class FakeExecutor:
    def __init__(self, hook=None, fail_on=None):
        self.acts, self.hook, self.fail_on = [], hook, fail_on

    def run(self, act, elements=None):
        self.acts.append(act)
        if self.hook:
            self.hook(act)
        if self.fail_on and act.get("a") == self.fail_on:
            return Result(False, "boom")
        return Result(True, "ok")


class FakeGate:
    def __init__(self, confirm=True, answer="blue"):
        self._c, self._a, self.prompts = confirm, answer, []

    def confirm(self, p):
        self.prompts.append(p)
        return self._c

    def ask(self, q):
        self.prompts.append(q)
        return self._a


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def say(self, t):
        self.said.append(t)

    def stop(self):
        pass


@pytest.fixture
def cfg():
    c = load_config("/nonexistent/config.yaml")
    c.tts["ack"] = False
    c.agent["max_steps"] = 12
    c.agent["instant_commands"] = False
    return c


@pytest.fixture
def make_agent(cfg):
    def _make(scripts, confirm=True, vary=False, hook=None, fail_on=None):
        llm = FakeLLM(scripts)
        ex = FakeExecutor(hook, fail_on)
        gate = FakeGate(confirm)
        agent = Agent(cfg, llm, FakeScreen(vary), ex, SafetyPolicy(cfg), gate,
                      FakeSpeaker(), None, None, title_fn=lambda: "Notepad")
        return agent, llm, ex, gate
    return _make
