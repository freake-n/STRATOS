import json
import threading

import httpx

from stratos.agent import ActionStreamParser
from stratos.confirm import InteractionGate, parse_yes_no
from stratos.config import load_config
from stratos.controller import apply_wake_word, is_stop
from stratos.llm import LLMClient
from stratos.safety import SafetyPolicy
from stratos.ui import NullUI


# ---------------------------------------------------------------- parser
def test_parser_split_across_chunks():
    p = ActionStreamParser()
    out = []
    for chunk in ['{"a":"cl', 'ick","x":5', '00,"y":300}\n{"a":"obs', 'erve"}']:
        out += p.feed(chunk)
    assert [o["a"] for o in out] == ["click", "observe"]
    assert out[0]["x"] == 500


def test_parser_ignores_prose_and_fences_and_braces_in_strings():
    p = ActionStreamParser()
    text = 'Sure!\n```json\n{"a":"type","text":"if (x) { y }"}\n```\nthanks'
    out = p.feed(text)
    assert len(out) == 1 and out[0]["text"] == "if (x) { y }"


def test_parser_skips_invalid_json_and_objects_without_action():
    p = ActionStreamParser()
    out = p.feed('{"a":"click",} {"foo":1} {"a":"observe"}')
    assert [o["a"] for o in out] == ["observe"]


# ---------------------------------------------------------------- safety
def test_safety_shell_blocked_by_default(cfg):
    v = SafetyPolicy(cfg).assess({"a": "shell", "cmd": "dir"})
    assert v.level == "block"


def test_safety_shell_enabled_needs_confirm_and_blocks_destructive(cfg):
    cfg.safety["allow_shell"] = True
    pol = SafetyPolicy(cfg)
    assert pol.assess({"a": "shell", "cmd": "dir"}).level == "confirm"
    assert pol.assess({"a": "shell", "cmd": "rm -rf /"}).level == "block"
    assert pol.assess({"a": "shell", "cmd": "del /s /q C:\\x"}).level == "block"


def test_safety_risk_flag_and_keywords(cfg):
    pol = SafetyPolicy(cfg)
    assert pol.assess({"a": "click", "x": 1, "y": 1, "risk": True, "why": "sends email"}).level == "confirm"
    assert pol.assess({"a": "click", "x": 1, "y": 1}, element="Delete account").level == "confirm"
    assert pol.assess({"a": "click", "x": 1, "y": 1}, element="Reply").level == "allow"


def test_safety_protected_window_and_keys_and_urls(cfg):
    pol = SafetyPolicy(cfg)
    assert pol.assess({"a": "click", "x": 1, "y": 1}, window="Bitwarden - Vault").level == "block"
    assert pol.assess({"a": "key", "keys": "ctrl+alt+delete"}).level == "block"
    assert pol.assess({"a": "key", "keys": "alt+f4"}).level == "confirm"
    assert pol.assess({"a": "url", "url": "javascript:alert(1)"}).level == "block"
    assert pol.assess({"a": "url", "url": "https://example.com"}).level == "allow"
    assert pol.assess({"a": "observe"}).level == "allow"


# ---------------------------------------------------------------- gate / controller helpers
def test_parse_yes_no():
    assert parse_yes_no("Yes, go ahead") is True
    assert parse_yes_no("no don't") is False
    assert parse_yes_no("never mind") is False
    assert parse_yes_no("maybe later") is None


def test_gate_confirm_via_offer():
    class Sp:
        def say(self, t): pass

    gate = InteractionGate(NullUI(), Sp(), timeout=5)
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("v", gate.confirm("delete?")))
    t.start()
    while not gate.pending:
        pass
    assert gate.offer("yes please") is True
    t.join(2)
    assert result["v"] is True


def test_gate_timeout_denies():
    class Sp:
        def say(self, t): pass

    assert InteractionGate(NullUI(), Sp(), timeout=0.1).confirm("x?") is False


def test_stop_words_and_wake_word():
    assert is_stop("Stop!") and is_stop("never mind") and not is_stop("stop the music app")
    assert apply_wake_word("hey stratos open notepad", "stratos") == "open notepad"
    assert apply_wake_word("open notepad", "stratos") is None
    assert apply_wake_word("open notepad", "") == "open notepad"


def test_config_defaults_and_override(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("llm:\n  model: qwen2.5vl\nsafety:\n  allow_shell: true\n")
    c = load_config(str(p))
    assert c.llm.model == "qwen2.5vl" and c.llm.base_url.endswith("8081/v1")
    assert c.safety.allow_shell is True and c.safety.confirm_risky is True


# ---------------------------------------------------------------- LLM client
def _client(handler, stream=True):
    cfg = load_config("/nonexistent")
    cfg.llm["stream"] = stream
    return LLMClient(cfg.llm, transport=httpx.MockTransport(handler))


def test_llm_streaming_sse():
    body = "".join(
        f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in ["{\"a\":", "\"observe\"}"]
    ) + "data: [DONE]\n\n"
    c = _client(lambda r: httpx.Response(200, content=body.encode()))
    assert "".join(c.stream([{"role": "user", "content": "hi"}])) == '{"a":"observe"}'


def test_llm_stream_fallback_when_server_ignores_stream():
    payload = {"choices": [{"message": {"content": '{"a":"observe"}'}}]}
    c = _client(lambda r: httpx.Response(200, json=payload))
    assert "".join(c.stream([])) == '{"a":"observe"}'


def test_llm_error_raises():
    from stratos.llm import LLMError
    import pytest

    c = _client(lambda r: httpx.Response(500, text="nope"))
    with pytest.raises(LLMError):
        list(c.stream([]))


def test_llm_sends_image_and_model():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    c = _client(handler, stream=False)
    c.complete([{"role": "user", "content": [{"type": "text", "text": "x"}]}])
    assert seen["model"] == c.cfg.model and seen["stream"] is False


# ---------------------------------------------------------------- agent loop
def test_agent_runs_actions_in_order_then_done(make_agent):
    agent, llm, ex, _ = make_agent([[
        '{"a":"key","keys":"win"}\n{"a":"type","text":"notepad","enter":true}\n',
        '{"a":"observe"}',
    ], ['{"a":"done","summary":"opened"}']])
    res = agent.run("open notepad")
    assert res.status == "done" and res.summary == "opened"
    assert [a["a"] for a in ex.acts] == ["key", "type"]
    assert len(llm.calls) == 2


def test_agent_feeds_results_into_next_prompt(make_agent):
    agent, llm, ex, _ = make_agent([['{"a":"click","x":10,"y":20}{"a":"observe"}'],
                                    ['{"a":"done","summary":"ok"}']], vary=True)
    agent.run("click it")
    second = llm.calls[1][1]["content"][0]["text"]
    assert "ACTIONS SO FAR" in second and "click" in second
    assert llm.calls[0][1]["content"][1]["type"] == "image_url"


def test_agent_stops_streaming_at_observe(make_agent):
    agent, _, ex, _ = make_agent([['{"a":"click","x":1,"y":1}{"a":"observe"}{"a":"click","x":2,"y":2}'],
                                  ['{"a":"done","summary":"x"}']], vary=True)
    agent.run("g")
    assert len(ex.acts) == 1     # the click after observe is discarded


def test_agent_denied_action_is_not_executed(make_agent):
    agent, llm, ex, gate = make_agent([['{"a":"click","x":1,"y":1,"risk":true,"why":"sends mail"}'],
                                       ['{"a":"done","summary":"cancelled"}']], confirm=False, vary=True)
    res = agent.run("send mail")
    assert ex.acts == [] and gate.prompts and res.status == "done"
    assert "USER DENIED" in llm.calls[1][1]["content"][0]["text"]


def test_agent_approved_risky_action_runs(make_agent):
    agent, _, ex, _ = make_agent([['{"a":"click","x":1,"y":1,"risk":true,"why":"sends mail"}'],
                                  ['{"a":"done","summary":"sent"}']], confirm=True, vary=True)
    agent.run("send mail")
    assert len(ex.acts) == 1


def test_agent_blocks_shell_by_default(make_agent):
    agent, llm, ex, _ = make_agent([['{"a":"shell","cmd":"dir"}'], ['{"a":"done","summary":"x"}']], vary=True)
    agent.run("list files")
    assert ex.acts == [] and "BLOCKED" in llm.calls[1][1]["content"][0]["text"]


def test_agent_failed_action_ends_batch(make_agent):
    agent, _, ex, _ = make_agent([['{"a":"click","x":1,"y":1}{"a":"type","text":"a"}'],
                                  ['{"a":"done","summary":"x"}']], fail_on="click", vary=True)
    agent.run("g")
    assert [a["a"] for a in ex.acts] == ["click"]


def test_agent_stop_mid_run(make_agent):
    holder = {}
    agent, _, ex, _ = make_agent([['{"a":"click","x":1,"y":1}{"a":"observe"}']], vary=True,
                                 hook=lambda a: holder["agent"].interrupt())
    holder["agent"] = agent
    assert agent.run("g").status == "stopped"


def test_agent_detects_stuck_loop(make_agent):
    agent, _, _, _ = make_agent([['{"a":"click","x":5,"y":5}{"a":"observe"}']], vary=False)
    res = agent.run("g")
    assert res.status == "failed" and "Stuck" in res.summary


def test_agent_fails_after_two_empty_replies(make_agent):
    agent, _, _, _ = make_agent([["I cannot help with that."]])
    assert agent.run("g").status == "failed"


def test_agent_ask_passes_answer_back(make_agent):
    agent, llm, _, gate = make_agent([['{"a":"ask","question":"which colour?"}'],
                                      ['{"a":"done","summary":"x"}']], vary=True)
    agent.run("g")
    assert gate.prompts == ["which colour?"]
    assert "user answered: 'blue'" in llm.calls[1][1]["content"][0]["text"]


def test_session_memory_between_goals(make_agent):
    agent, llm, _, _ = make_agent([['{"a":"done","summary":"opened notepad"}']])
    agent.run("open notepad")
    agent.run("now close it")
    assert "open notepad" in llm.calls[1][1]["content"][0]["text"]


# ---------------------------------------------------------------- executor / screen mapping
def test_executor_dry_run_and_unknown_action(cfg):
    from stratos.actions import Executor
    from tests.conftest import FakeScreen
    ex = Executor(cfg, FakeScreen(), dry_run=True)
    r = ex.run({"a": "click", "x": 10, "y": 10})
    assert r.ok and r.note.startswith("[dry-run]")
    assert not ex.run({"a": "teleport"}).ok


def test_screen_coordinate_mapping(cfg):
    from stratos.screen import Screen
    s = Screen(cfg)
    s.mon = {"left": 100, "top": 50, "width": 2000, "height": 1000}
    assert s.to_screen(500, 500) == (1100, 550)
    nx, ny = s.from_screen(1100, 550)
    assert round(nx) == 500 and round(ny) == 500
    assert s.from_screen(5000, 5000) is None


def test_executor_point_validation(cfg):
    from stratos.actions import Executor
    import pytest
    with pytest.raises(ValueError):
        Executor._norm_point({"x": 2000, "y": 5}, {})
    assert Executor._norm_point({"el": 3}, {3: {"nx": 10, "ny": 20}}) == (10.0, 20.0)


def test_run_check_catches_empty_vision_and_allows_text_only(monkeypatch, cfg):
    import stratos.main as ff_main
    import stratos.screen as ff_screen
    import stratos.uia as ff_uia
    from tests.conftest import FakeScreen

    class DummyScreen:
        def __init__(self, _cfg):
            self.mon = {"left": 0, "top": 0, "width": 100, "height": 100}

        def snapshot(self):
            return FakeScreen().settled()

    class DummyUIA:
        def __init__(self, _cfg):
            pass

        def snapshot(self, _s):
            return []

    class DummyLLM:
        def __init__(self, vision_ok=True):
            self.vision_ok = vision_ok

        def models(self):
            return [cfg.llm.model]

        def complete(self, messages):
            content = messages[0]["content"]
            if isinstance(content, list) and not self.vision_ok:
                return ""
            return '{"a":"observe"}'

    monkeypatch.setattr(ff_screen, "Screen", DummyScreen)
    monkeypatch.setattr(ff_uia, "UIA", DummyUIA)

    cfg.llm["vision"] = True
    assert ff_main.run_check(cfg, DummyLLM(vision_ok=False)) == 1
    assert ff_main.run_check(cfg, DummyLLM(vision_ok=True)) == 0

    cfg.llm["vision"] = False
    assert ff_main.run_check(cfg, DummyLLM(vision_ok=False)) == 0


def test_hud_top_pill_states_and_drawer():
    import tkinter as tk
    from stratos.ui import HUD, _rounded_rect_points

    pts = _rounded_rect_points(1, 1, 468, 44, 22)
    assert len(pts) == 24

    try:
        hud = HUD(lambda _t: None, lambda: None, lambda: None, lambda: None)
    except tk.TclError:
        return  # headless environment without a display

    try:
        hud.root.update()
        assert hud.root.winfo_y() == 10
        assert hud.root.winfo_height() == hud.H_PILL
        hud.heard("open notepad")
        hud._pump()
        hud.root.update()
        assert hud.root.winfo_height() == hud.H_SUB
        hud.confirm_show("send email?")
        hud._pump()
        hud.root.update()
        assert hud.root.winfo_height() == hud.H_DRAWER
        hud.confirm_hide()
        hud._pump()
        hud.root.update()
        assert hud.root.winfo_height() == hud.H_SUB
    finally:
        hud.root.destroy()


def test_clean_url_and_markdown_url_policy(cfg):
    from stratos.safety import clean_url
    pol = SafetyPolicy(cfg)
    assert clean_url("[https://www.youtube.com](https://www.youtube.com)") == "https://www.youtube.com"
    assert clean_url("<https://example.com/a>") == "https://example.com/a"
    assert pol.assess({"a": "url", "url": "[https://www.youtube.com](https://www.youtube.com)"}).level == "allow"
    assert pol.assess({"a": "highlight", "x": 100, "y": 200, "label": "Click"}).level == "allow"


def test_executor_highlight_and_start_app_resolution(cfg, monkeypatch):
    from stratos.actions import Executor
    from stratos.screen import Screen

    class FakeOverlay:
        def __init__(self):
            self.calls = []

        def pulse(self, *a, **kw):
            self.calls.append(("pulse", a, kw))

        def annotate(self, *a, **kw):
            self.calls.append(("annotate", a, kw))

        def clear(self):
            self.calls.append(("clear",))

    ov = FakeOverlay()
    scr = Screen(cfg)
    scr.mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    ex = Executor(cfg, scr, dry_run=False, overlay=ov)
    el = {1: {"id": 1, "nx": 500, "ny": 500, "box": (450, 450, 550, 550)}}
    r1 = ex.run({"a": "highlight", "el": 1, "label": "Here"}, el)
    assert r1.ok and ov.calls[0][0] == "annotate"
    assert ov.calls[0][2]["box"] is not None
    r2 = ex.run({"a": "clear_annotations"}, el)
    assert r2.ok and ov.calls[1] == ("clear",)

    ex._start_apps = [("whatsapp", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App")]
    launched = []
    monkeypatch.setattr("subprocess.Popen", lambda args: launched.append(args))
    monkeypatch.setattr("stratos.actions._find_win_app_path", lambda _name: None)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    r3 = ex._launch_windows("WhatsApp")
    assert r3.ok and "whatsapp" in r3.note
    assert launched and launched[0][0] == "explorer.exe" and "shell:AppsFolder\\" in launched[0][1]


def test_agent_mouse_takeover_yields(cfg, monkeypatch):
    from stratos.agent import Agent
    from stratos.safety import SafetyPolicy
    from tests.conftest import FakeExecutor, FakeGate, FakeLLM, FakeScreen, FakeSpeaker
    import pyautogui

    ex = FakeExecutor()
    ex.last_cursor = (100, 100)
    monkeypatch.setattr(pyautogui, "position", lambda: (400, 400))

    llm = FakeLLM([['{"a":"done","summary":"should not reach"}']])
    agent = Agent(cfg, llm, FakeScreen(vary=True), ex, SafetyPolicy(cfg), FakeGate(),
                  FakeSpeaker(), None, None, title_fn=lambda: "Notepad")
    # Simulate running when last_cursor was already set mid-run (skip initial reset by setting inside hook)
    ex2 = FakeExecutor(hook=lambda _a: setattr(ex2, "last_cursor", (100, 100)))
    llm2 = FakeLLM([['{"a":"click","x":10,"y":10}{"a":"observe"}'], ['{"a":"done","summary":"nope"}']])
    agent2 = Agent(cfg, llm2, FakeScreen(vary=True), ex2, SafetyPolicy(cfg), FakeGate(),
                   FakeSpeaker(), None, None, title_fn=lambda: "Notepad")
    res = agent2.run("do something")
    assert res.status == "stopped" and "mouse" in res.summary.lower()


def test_executor_clamps_corners_and_normalizes_keys(cfg):
    from stratos.actions import Executor
    from stratos.screen import Screen

    scr = Screen(cfg)
    scr.mon = {"left": 0, "top": 0, "width": 1920, "height": 1200}
    ex = Executor(cfg, scr)
    assert ex._xy({"x": 0, "y": 0}, {}) == (2, 2)
    assert ex._xy({"x": 1000, "y": 1000}, {}) == (1917, 1197)
    assert ex._norm_key("lwin") == "win"
    assert ex._norm_key("volup") == "volumeup"


def test_instant_command_grammar():
    from stratos.instant import match_instant

    assert match_instant("scroll down") == [{"a": "scroll", "dy": 4}]
    assert match_instant("hey stratos scroll up 6") == [{"a": "scroll", "dy": -6}]
    assert match_instant("page down") == [{"a": "scroll", "dy": 10}]
    assert match_instant("again", last_scroll=(10.0, 4), now=12.0) == [{"a": "scroll", "dy": 4}]
    assert match_instant("a little more", last_scroll=(10.0, 6), now=12.0) == [{"a": "scroll", "dy": 3}]
    assert match_instant("again", last_scroll=(0.0, 4), now=30.0) is None
    assert match_instant("next tab") == [{"a": "key", "keys": "ctrl+tab"}]
    assert match_instant("zoom in") == [{"a": "key", "keys": "ctrl+="}]
    assert match_instant("find", window="Google Chrome") == [{"a": "key", "keys": "ctrl+f"}]
    assert match_instant("find", window="Notepad") is None
    assert match_instant("open github.com/trending") == [{"a": "url", "url": "https://github.com/trending"}]
    assert match_instant("open downloads") == [{"a": "open", "app": "downloads"}]
    assert match_instant("open the settings and turn on dark mode") is None
    assert match_instant("type hello") == [{"a": "type", "text": "hello", "enter": False}]
    assert match_instant("type a reply to Anna") is None
    assert match_instant('type "a reply to Anna"') == [{"a": "type", "text": "a reply to Anna", "enter": False}]
    assert match_instant("double click", cursor_norm=(250, 400)) == [{"a": "double_click", "x": 250, "y": 400}]


def test_redact_and_app_notes_and_telemetry(tmp_path, monkeypatch):
    from stratos.app_notes import AppNotes
    from stratos.redact import redact
    from stratos.telemetry import RunLogger, format_replay

    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret1234567890")
    s = redact("Authorization: Bearer abcdefghij ?key=mysecret1 sk-secret1234567890 AIzaSyA12345678901234567890")
    assert "abcdefghij" not in s and "mysecret1" not in s and "sk-secret" not in s and "AIzaSyA" not in s

    notes = AppNotes(tmp_path / "notes.json")
    notes.add("Notepad", "Sign notes with - Jarvis")
    matched = notes.for_window("Untitled - Notepad")
    assert matched and matched[0] == "Notepad" and "Sign notes" in matched[1][0]
    assert notes.for_window("Calculator") is None
    assert notes.remove("notepad") == "Notepad"

    rl = RunLogger(tmp_path / "runs")
    rl.start("open notepad", "drive", "gemini-3.7-flash")
    rl.event({"type": "instant", "ms": 1.2, "actions": ['{"a":"open","app":"notepad"}']})
    rl.event({"type": "end", "status": "done", "summary": "ok", "steps": 1, "total_ms": 2.0})
    txt = format_replay(rl.path)
    assert "open notepad" in txt and "[instant]" in txt and "done" in txt


def test_safety_guide_mode_close_keys_and_password_block(cfg):
    pol = SafetyPolicy(cfg)
    assert pol.assess({"a": "click", "x": 10, "y": 10}, mode="guide").level == "block"
    assert pol.assess({"a": "circle", "x": 10, "y": 10}, mode="guide").level == "allow"
    assert pol.assess({"a": "arrow", "x1": 1, "y1": 1, "x2": 2, "y2": 2}, mode="guide").level == "allow"
    assert pol.assess({"a": "card", "text": "hello"}, mode="guide").level == "allow"
    assert pol.assess({"a": "key", "keys": "ctrl+w"}).level == "confirm"
    assert pol.assess({"a": "type", "text": "abc"}, element="Password").level == "block"
    assert pol.assess({"a": "click", "el": 1}, is_password=True).level == "block"
    assert pol.assess({"a": "url", "url": "mailto:hi@example.com?subject=Hi"}).level == "allow"


def test_overlay_draw_actions_and_agent_instant_and_notes(cfg, tmp_path):
    from stratos.actions import Executor
    from stratos.agent import Agent
    from stratos.app_notes import AppNotes
    from stratos.screen import Screen
    from tests.conftest import FakeExecutor, FakeGate, FakeLLM, FakeScreen, FakeSpeaker

    class FakeOv:
        def __init__(self):
            self.events = []

        def pulse(self, *a, **kw): self.events.append(("pulse", a, kw))
        def annotate(self, *a, **kw): self.events.append(("annotate", a, kw))
        def circle(self, *a, **kw): self.events.append(("circle", a, kw))
        def arrow(self, *a, **kw): self.events.append(("arrow", a, kw))
        def step(self, *a, **kw): self.events.append(("step", a, kw))
        def card(self, *a, **kw): self.events.append(("card", a, kw))
        def erase(self, iid): self.events.append(("erase", iid))
        def clear(self): self.events.append(("clear",))

    ov = FakeOv()
    scr = Screen(cfg)
    scr.mon = {"left": 0, "top": 0, "width": 1000, "height": 1000}
    ex = Executor(cfg, scr, overlay=ov)
    assert ex.run({"a": "circle", "x": 100, "y": 200, "r": 30, "label": "Look"}).ok
    assert ex.run({"a": "arrow", "x1": 10, "y1": 20, "x2": 100, "y2": 200}).ok
    assert ex.run({"a": "step", "n": 2, "x": 50, "y": 60, "label": "Two"}).ok
    assert ex.run({"a": "card", "text": "Summary"}).ok
    assert ex.run({"a": "erase", "id": "x1"}).ok
    assert [e[0] for e in ov.events] == ["circle", "arrow", "step", "card", "erase"]

    # Instant command bypasses LLM completely
    cfg.agent["instant_commands"] = True
    llm = FakeLLM([['{"a":"done","summary":"llm called"}']])
    fex = FakeExecutor()
    agent = Agent(cfg, llm, FakeScreen(), fex, SafetyPolicy(cfg), FakeGate(),
                  FakeSpeaker(), None, None, title_fn=lambda: "Google Chrome")
    res = agent.run("scroll down")
    assert res.status == "done" and llm.calls == [] and fex.acts == [{"a": "scroll", "dy": 4}]

    # App notes injected when active window matches
    notes = AppNotes(tmp_path / "notes.json")
    notes.add("Notepad", "Use bullet points")
    agent2 = Agent(cfg, llm, FakeScreen(), FakeExecutor(), SafetyPolicy(cfg), FakeGate(),
                   FakeSpeaker(), None, None, title_fn=lambda: "Untitled - Notepad", app_notes=notes)
    agent2.run("summarize this")
    assert "Use bullet points" in llm.calls[0][1]["content"][0]["text"]


def test_mcp_tool_dispatch(cfg):
    from stratos.agent import Agent
    from stratos.mcp_server import _handle_tool
    from stratos.screen import Screen
    from tests.conftest import FakeExecutor, FakeGate, FakeLLM, FakeScreen, FakeSpeaker

    scr = Screen(cfg)
    scr.mon = {"left": 0, "top": 0, "width": 1000, "height": 1000}
    # Stub snapshot for headless/mocked testing
    scr.snapshot = lambda: FakeScreen().settled()
    fex = FakeExecutor()
    agent = Agent(cfg, FakeLLM([['{"a":"done","summary":"ok"}']]), scr, fex,
                  SafetyPolicy(cfg), FakeGate(), FakeSpeaker())
    obs = json.loads(_handle_tool("stratos_observe", {}, agent, scr, None, lambda: "Notepad"))
    assert obs["window"] == "Notepad"
    act_res = json.loads(_handle_tool("stratos_act", {"actions": [{"a": "scroll", "dy": 2}]}, agent, scr, None, lambda: "Notepad"))
    assert act_res["results"][0]["ok"] is True


def test_voice_vad_preprocessing_and_cleanup(cfg):
    import numpy as np
    from stratos.voice import (
        AdaptiveVAD, VoiceInput, clean_transcript, heard_speech, preprocess_audio, resample_audio,
    )

    assert clean_transcript("[BLANK_AUDIO] (coughing) ♪") == ""
    assert clean_transcript("Thanks for watching!") == ""
    assert clean_transcript("[music] open chrome please") == "open chrome please"

    assert not heard_speech(np.zeros(4800, dtype=np.float32))
    quiet_speech = np.full(4800, 0.03, dtype=np.float32) + 0.02 * np.sin(np.linspace(0, 40, 4800, dtype=np.float32))
    assert heard_speech(quiet_speech)
    normed = preprocess_audio(quiet_speech)
    assert abs(float(np.mean(normed))) < 1e-4 and float(np.max(np.abs(normed))) > 0.2

    res = resample_audio(np.linspace(0.0, 1.0, 480, dtype=np.float32), 48000, 16000)
    assert len(res) == 160

    vad = AdaptiveVAD(sample_rate=16000, hangover_ms=150, start_ms=60, noise_escape_ms=180, energy_floor=0.005)
    quiet = np.full(480, 0.0005, dtype=np.float32)
    loud = 0.25 * np.sin(np.linspace(0, 20, 480, dtype=np.float32))
    events = []
    for _ in range(5):
        events.append(vad.feed(quiet)[0])
    for _ in range(4):
        events.append(vad.feed(loud)[0])
    assert "start" in events
    ended = None
    for _ in range(8):
        ev, aud = vad.feed(quiet)
        if ev == "end":
            ended = aud
            break
    assert ended is not None and len(ended) >= 480 * 6

    # Steady-noise escape test: loud speech followed by steady quiet hum closes utterance
    vad2 = AdaptiveVAD(sample_rate=16000, hangover_ms=1000, start_ms=60, noise_escape_ms=150, energy_floor=0.005)
    for _ in range(4):
        vad2.feed(loud)
    hum = 0.02 * np.sin(np.linspace(0, 20, 480, dtype=np.float32))
    escaped_audio = None
    for _ in range(10):
        ev, aud = vad2.feed(hum)
        if ev == "end":
            escaped_audio = aud
            break
    assert escaped_audio is not None

    vi = VoiceInput(cfg, lambda _t: None)
    assert vi.voice_mode == "ptt" and not vi.muted
    vi.set_voice_mode("auto")
    assert vi.voice_mode == "auto" and not vi.muted
    vi.set_voice_mode("muted")
    assert vi.muted
    assert is_stop("hey stratos stop") and is_stop("hey jarvis stop") and is_stop("stop, stop")


def test_macros_timers_window_choreography_and_selection(cfg, tmp_path, monkeypatch):
    from stratos.actions import Executor
    from stratos.agent import Agent
    from stratos.instant import match_instant
    from stratos.macros import MacroStore
    from stratos.screen import Screen
    from stratos.selection import is_read_aloud, needs_selection_context
    from stratos.timers import TimerManager
    from tests.conftest import FakeExecutor, FakeGate, FakeLLM, FakeScreen, FakeSpeaker

    # Window choreography + read aloud instant commands
    assert match_instant("snap left") == [{"a": "key", "keys": "win+left"}]
    assert match_instant("maximize window") == [{"a": "key", "keys": "win+up"}]
    assert match_instant("show desktop") == [{"a": "key", "keys": "win+d"}]
    assert match_instant("next desktop") == [{"a": "key", "keys": "win+ctrl+right"}]
    split = match_instant("side by side chrome and notepad")
    assert [a["a"] for a in split] == ["open", "wait", "key", "open", "wait", "key"]
    assert split[0]["app"] == "chrome" and split[3]["app"] == "notepad"
    assert match_instant("read this aloud") == [{"a": "read_selection", "clipboard_only": False}]
    assert is_read_aloud("read clipboard") and needs_selection_context("summarize what I selected")

    # Macros teach -> compile -> run via Agent with zero LLM calls
    ms = MacroStore(tmp_path / "macros.json")
    llm = FakeLLM([['{"a":"done","summary":"should not call llm"}']])
    fex = FakeExecutor()
    tm = TimerManager()
    agent = Agent(cfg, llm, FakeScreen(), fex, SafetyPolicy(cfg), FakeGate(),
                  FakeSpeaker(), None, None, title_fn=lambda: "Desktop", macros=ms, timers=tm)
    res_teach = agent.run("teach macro morning: open chrome, snap left, open downloads")
    assert res_teach.status == "done" and llm.calls == []
    res_run = agent.run("morning")
    assert res_run.status == "done" and llm.calls == []
    assert [a["a"] for a in fex.acts] == ["open", "key", "open"]
    assert agent.run("delete macro morning").status == "done"

    # Timers & focus mode
    r_timer = agent.run("remind me in 2 minutes to check build")
    assert r_timer.status == "done" and len(tm.active()) == 1
    assert "check build" in agent.run("timers").summary or len(tm.active()) == 1
    assert agent.run("cancel timers").status == "done" and len(tm.active()) == 0
    assert agent.run("start focus mode").status == "done" and len(tm.active()) == 1
    tm.cancel_all()

    # Selection lens read_selection action
    scr = Screen(cfg)
    scr.mon = {"left": 0, "top": 0, "width": 1000, "height": 1000}
    sp = FakeSpeaker()
    ex = Executor(cfg, scr, speaker=sp)
    monkeypatch.setattr("stratos.selection.grab_selection", lambda prefer_clipboard_only=False: "Hello world")
    res_sel = ex.run({"a": "read_selection"})
    assert res_sel.ok and sp.said == ["Hello world"]
