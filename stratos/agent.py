"""The agent loop: instant commands -> see -> think (streaming) -> act as each action line arrives -> repeat."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field

from .instant import match_instant
from .llm import LLMError, image_part
from .macros import MacroStore
from .prompts import SYSTEM_PROMPT, build_user_text
from .redact import redact
from .screen import thumb_diff
from .selection import grab_selection, needs_selection_context
from .telemetry import RunLogger
from .timers import TimerManager
from .uia import active_window_title


class ActionStreamParser:
    """Pulls complete JSON objects out of a token stream, tolerating prose and code fences."""

    def __init__(self) -> None:
        self.depth = 0
        self.in_str = False
        self.esc = False
        self.cur: list[str] = []

    def feed(self, text: str) -> list[dict]:
        out: list[dict] = []
        for ch in text:
            if self.depth == 0:
                if ch == "{":
                    self.depth, self.cur, self.in_str, self.esc = 1, ["{"], False, False
                continue
            self.cur.append(ch)
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif ch == "\\":
                    self.esc = True
                elif ch == '"':
                    self.in_str = False
            elif ch == '"':
                self.in_str = True
            elif ch == "{":
                self.depth += 1
            elif ch == "}":
                self.depth -= 1
                if self.depth == 0:
                    raw, self.cur = "".join(self.cur), []
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(obj, dict) and "a" in obj:
                        out.append(obj)
        return out


@dataclass
class RunResult:
    status: str          # done | failed | stopped | max_steps | error
    summary: str
    steps: int = 0


@dataclass
class _Step:
    n: int
    goal: str
    title: str
    el_map: dict
    results: list = field(default_factory=list)
    executed: list = field(default_factory=list)
    seen: int = 0
    final: RunResult | None = None


def describe(act: dict) -> str:
    slim = {k: v for k, v in act.items() if k != "why"}
    return redact(json.dumps(slim, separators=(",", ":"), ensure_ascii=False)[:120])


class _NullSpeaker:
    def say(self, text: str) -> None: ...
    def stop(self) -> None: ...


class _NullUI:
    def status(self, s): ...
    def log(self, s): ...
    def heard(self, s): ...
    def confirm_show(self, p): ...
    def confirm_hide(self): ...


class Agent:
    def __init__(self, cfg, llm, screen, executor, policy, gate, speaker=None, ui=None,
                 uia=None, title_fn=active_window_title, app_notes=None, logger=None,
                 macros=None, timers=None):
        self.cfg = cfg
        self.llm = llm
        self.screen = screen
        self.executor = executor
        self.policy = policy
        self.gate = gate
        self.speaker = speaker or _NullSpeaker()
        self.ui = ui or _NullUI()
        self.uia = uia
        self.title_fn = title_fn
        self.app_notes = app_notes
        self.logger = logger or RunLogger(enabled=bool(getattr(cfg.agent, "telemetry", False)))
        self.macros = macros or MacroStore()
        self.timers = timers or TimerManager(self.ui, self.speaker, getattr(executor, "overlay", None))
        self.mode = str(getattr(cfg.agent, "mode", "drive")).lower()
        self.stop_event = threading.Event()
        self.session: list[str] = []

    def set_mode(self, mode: str) -> None:
        m = str(mode).lower()
        if m in ("drive", "guide", "dry-run"):
            self.mode = m
            if hasattr(self.executor, "dry_run"):
                self.executor.dry_run = (m == "dry-run")

    def interrupt(self) -> None:
        self.stop_event.set()

    def _user_took_mouse(self) -> bool:
        if self.mode == "guide" or not getattr(self.cfg.agent, "mouse_takeover", True):
            return False
        last = getattr(self.executor, "last_cursor", None)
        if not last:
            return False
        try:
            import pyautogui
            px, py = pyautogui.position()
            return ((px - last[0]) ** 2 + (py - last[1]) ** 2) ** 0.5 > 75
        except Exception:
            return False

    def _cursor_norm(self) -> tuple[float, float] | None:
        try:
            import pyautogui
            px, py = pyautogui.position()
            fn = getattr(self.screen, "from_screen", None)
            return fn(px, py) if fn else None
        except Exception:
            return None

    def _try_instant(self, goal: str, title: str, t_run: float) -> RunResult | None:
        if self.mode == "guide" or not getattr(self.cfg.agent, "instant_commands", True):
            return None
        acts = match_instant(
            goal,
            window=title,
            cursor_norm=self._cursor_norm(),
            last_scroll=getattr(self.executor, "last_scroll", None),
        )
        if not acts:
            return None
        t0 = time.perf_counter()
        st = _Step(0, goal, title, {})
        self.ui.status("Acting")
        for act in acts:
            if self._handle(act, st):
                break
        if st.final:
            return self._finish(st.final.status, st.final.summary, 0, goal, t_run)
        ms = (time.perf_counter() - t0) * 1000
        self.ui.log(f"instant ({ms:.0f} ms): {' | '.join(st.results)}")
        self.logger.event({"type": "instant", "ms": round(ms, 2), "actions": [describe(a) for a in acts]})
        summary = st.results[-1] if st.results else "Done."
        ok = all(r.startswith("OK ") for r in st.results) if st.results else True
        return self._finish("done" if ok else "failed", summary, 1, goal, t_run)

    # ------------------------------------------------------------------
    def run(self, goal: str) -> RunResult:
        self.stop_event.clear()
        if hasattr(self.executor, "last_cursor"):
            self.executor.last_cursor = None
        t_run = time.perf_counter()
        max_steps = int(self.cfg.agent.max_steps)
        vision = bool(self.cfg.llm.vision)
        history: list[str] = []
        prev_thumb, prev_sig, same, empty, hint = None, None, 0, 0, ""

        self.logger.start(goal, self.mode, str(self.cfg.llm.model))

        title0 = self.title_fn()

        # 1. Timers / reminders & teachable voice macros
        if t_res := self.timers.handle_command(goal):
            log_msg, spoken = t_res
            self.ui.log(log_msg)
            return self._finish("done", spoken, 1, goal, t_run)

        try:
            if m_res := self.macros.handle_command(goal):
                log_msg, spoken = m_res
                self.ui.log(log_msg)
                return self._finish("done", spoken, 1, goal, t_run)
        except ValueError as e:
            return self._finish("failed", str(e), 0, goal, t_run)

        if resolved := self.macros.resolve(goal):
            m_name, m_steps = resolved
            compiled = self.macros.compile_steps(m_steps, window=title0)
            if compiled and self.mode != "guide":
                st = _Step(0, goal, title0, {})
                self.ui.status("Acting")
                self.ui.log(f"macro '{m_name}' ({len(compiled)} actions)")
                for act in compiled:
                    if self._handle(act, st):
                        break
                if st.final:
                    return self._finish(st.final.status, st.final.summary, 1, goal, t_run)
                return self._finish("done", f"Ran macro {m_name}.", 1, goal, t_run)
            goal = f"Execute saved macro {m_name!r} in order: " + "; ".join(m_steps)

        # 2. Instant ~1ms grammar
        instant_res = self._try_instant(goal, title0, t_run)
        if instant_res is not None:
            return instant_res

        selected_text = grab_selection() if needs_selection_context(goal) else None

        self.ui.status("On it")
        if self.cfg.tts.ack:
            self.speaker.say("On it.")

        for n in range(1, max_steps + 1):
            if self.stop_event.is_set():
                return self._finish("stopped", "Stopped.", n - 1, goal, t_run)
            if self._user_took_mouse():
                return self._finish("stopped", "Yielded to your mouse movement.", n - 1, goal, t_run)

            self.ui.status("Looking")
            t_settle0 = time.perf_counter()
            try:
                frame = self.screen.settled()
            except Exception as e:  # noqa: BLE001
                return self._finish("error", redact(f"Screen capture failed: {e}"), n - 1, goal, t_run)
            settle_ms = (time.perf_counter() - t_settle0) * 1000
            if self._user_took_mouse():
                return self._finish("stopped", "Yielded to your mouse movement.", n - 1, goal, t_run)

            title = self.title_fn()
            t_uia0 = time.perf_counter()
            elements = self.uia.snapshot(self.screen) if self.uia else []
            uia_ms = (time.perf_counter() - t_uia0) * 1000
            st = _Step(n, goal, title, {e["id"]: e for e in elements})

            notes = None
            if self.app_notes:
                matched = self.app_notes.for_window(title)
                if matched:
                    notes = matched[1]

            text = build_user_text(
                goal, n, max_steps, self.session, history, title, elements, hint, vision,
                mode=self.mode, app_notes=notes, selected_text=selected_text if n == 1 else None,
            )
            content = [{"type": "text", "text": text}]
            if vision:
                content.append(image_part(frame.jpeg))
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ]

            self.ui.status("Thinking")
            parser = ActionStreamParser()
            t_llm0 = time.perf_counter()
            ttfa_ms = 0.0
            exec_ms = 0.0
            first = True
            try:
                stream = self.llm.stream(messages)
                try:
                    for chunk in stream:
                        if self.stop_event.is_set():
                            break
                        end_batch = False
                        for act in parser.feed(chunk):
                            if first:
                                ttfa_ms = (time.perf_counter() - t_llm0) * 1000
                                self.ui.log(f"first action in {ttfa_ms / 1000:.1f}s")
                                self.ui.status("Acting")
                                first = False
                            st.seen += 1
                            te0 = time.perf_counter()
                            stop_batch = self._handle(act, st)
                            exec_ms += (time.perf_counter() - te0) * 1000
                            if stop_batch:
                                end_batch = True
                                break
                        if end_batch:
                            break
                finally:
                    close = getattr(stream, "close", None)
                    if close:
                        close()
            except LLMError as e:
                return self._finish("error", redact(f"Model error: {e}"), n, goal, t_run)

            llm_ms = (time.perf_counter() - t_llm0) * 1000
            self.logger.event({
                "type": "step", "step": n, "window": title,
                "settle_ms": round(settle_ms, 1), "uia_ms": round(uia_ms, 1),
                "ttfa_ms": round(ttfa_ms, 1), "llm_ms": round(llm_ms, 1), "exec_ms": round(exec_ms, 1),
            })

            if st.final:
                return self._finish(st.final.status, st.final.summary, n, goal, t_run)
            if self.stop_event.is_set():
                return self._finish("stopped", "Stopped.", n, goal, t_run)

            hint = ""
            if st.seen == 0:
                empty += 1
                if empty >= 2:
                    return self._finish("failed", "The model returned no usable actions.", n, goal, t_run)
                hint = "WARNING: your last reply had no valid action JSON. Reply with NDJSON only."
            else:
                empty = 0

            sig = tuple(describe(a) for a in st.executed)
            unchanged = prev_thumb is not None and thumb_diff(prev_thumb, frame.thumb) < 0.5
            same = same + 1 if (sig and sig == prev_sig and unchanged) else 0
            prev_sig, prev_thumb = sig, frame.thumb
            if same >= 4:
                return self._finish("failed", "Stuck: repeating an action with no visible effect.", n, goal, t_run)
            if same >= 1:
                hint = ("WARNING: your last action had no visible effect on the screen. "
                        "Do something different (other target, shortcut, or scroll).")

            if st.executed or st.results:
                acts = "; ".join(describe(a) for a in st.executed) or "(none)"
                history.append(f"step {n}: {acts} -> {' | '.join(st.results) or 'ok'}")

        return self._finish("max_steps", "Ran out of steps before finishing.", max_steps, goal, t_run)

    # ------------------------------------------------------------------
    def _handle(self, act: dict, st: _Step) -> bool:
        """Process one action. Returns True when the current batch should end."""
        name = str(act.get("a", "")).lower()
        if name == "observe":
            return True
        if name == "done":
            st.final = RunResult("done", str(act.get("summary", "Done.")), st.n)
            return True
        if name == "say":
            self.speaker.say(str(act.get("text", ""))[:200])
            return False
        if name == "ask":
            ans = self.gate.ask(str(act.get("question", "?")))
            st.results.append(f"user answered: {ans!r}" if ans else "user did not answer")
            return True

        elname = ""
        is_pw = False
        try:
            if act.get("el") is not None:
                el = st.el_map.get(int(act["el"]), {})
                elname = el.get("name", "")
                is_pw = bool(el.get("password", False))
        except (TypeError, ValueError):
            pass

        verdict = self.policy.assess(
            act, goal=st.goal, window=st.title, element=elname, is_password=is_pw, mode=self.mode,
        )
        if verdict.level == "block":
            self.ui.log(f"BLOCKED {describe(act)}: {verdict.reason}")
            st.results.append(f"BLOCKED {name}: {verdict.reason}")
            return True
        if verdict.level == "confirm":
            self.ui.status("Waiting for you")
            if not self.gate.confirm(f"{describe(act)} ({verdict.reason}). Proceed?"):
                self.ui.log(f"DENIED {describe(act)}")
                st.results.append(f"USER DENIED {name}: do not retry it")
                return True
            self.ui.status("Acting")

        self.ui.log(describe(act))
        res = self.executor.run(act, st.el_map)
        st.executed.append(act)
        st.results.append(("OK " if res.ok else "FAILED ") + redact(res.note))
        if res.fatal:
            st.final = RunResult("stopped", "Failsafe triggered.", st.n)
            return True
        return not res.ok   # a failed action invalidates the rest of the batch

    def _finish(self, status: str, summary: str, steps: int, goal: str, t_run: float = 0.0) -> RunResult:
        keep = int(self.cfg.agent.session_memory)
        summary = redact(summary)
        self.session.append(f"{goal!r} -> {status}: {summary}")
        self.session = self.session[-keep:]
        self.logger.event({
            "type": "end", "status": status, "summary": summary, "steps": steps,
            "total_ms": round((time.perf_counter() - t_run) * 1000, 1) if t_run else 0.0,
        })
        if status == "stopped":
            ov = getattr(self.executor, "overlay", None)
            if ov:
                ov.clear()
        if status in ("done", "failed", "error", "max_steps"):
            self.speaker.say(summary)
        self.ui.status("Idle")
        return RunResult(status, summary, steps)
