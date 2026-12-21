"""STRATOS entry point."""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time


def _win_app_setup() -> None:
    """Make mss/pyautogui agree on HiDPI pixels, set AppUserModelID, and ensure valid stdio in windowed builds."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("stratos.desktop.agent")  # type: ignore[attr-defined]
        except Exception:
            pass


def _dpi_awareness() -> None:
    _win_app_setup()


def run_check(cfg, llm) -> int:
    from .llm import image_part

    ok = True
    print(f"LLM endpoint: {cfg.llm.base_url}  model: {cfg.llm.model}")
    try:
        ids = llm.models()
        print("  models:", ", ".join(ids[:8]) or "(none listed)")
        if ids and cfg.llm.model not in ids:
            print(f"  WARNING: configured model {cfg.llm.model!r} is not in endpoint model list")
    except Exception as e:  # noqa: BLE001
        print("  could not list models (not fatal for some servers):", e)
    try:
        out = llm.complete([{"role": "user", "content": 'Reply with exactly: {"a":"observe"}'}])
        if out.strip():
            print("  chat OK:", out.strip()[:80])
        else:
            print("  chat FAILED: empty response")
            ok = False
    except Exception as e:  # noqa: BLE001
        print("  chat FAILED:", e)
        ok = False

    from .screen import Screen
    frame = None
    try:
        frame = Screen(cfg).snapshot()
        print(f"  screen OK: {frame.width}x{frame.height} frame, {len(frame.jpeg) // 1024} KB JPEG")
    except Exception as e:  # noqa: BLE001
        print("  screen FAILED:", e)
        ok = False

    if cfg.llm.vision and frame is not None:
        try:
            vout = llm.complete([{
                "role": "user",
                "content": [
                    {"type": "text", "text": 'Reply with exactly: {"a":"observe"}'},
                    image_part(frame.jpeg),
                ],
            }])
            if vout.strip():
                print("  vision OK:", vout.strip()[:80])
            else:
                print("  vision FAILED: empty response for image input "
                      "(set llm.vision: false in config.yaml for text+UIA mode, or enable vision auth/cookies)")
                ok = False
        except Exception as e:  # noqa: BLE001
            print("  vision FAILED:", e)
            ok = False
    elif not cfg.llm.vision:
        print("  vision: disabled in config (text + UI Automation mode)")

    if cfg.agent.use_uia:
        from .uia import UIA
        s = Screen(cfg)
        s.snapshot()
        els = UIA(cfg).snapshot(s)
        print(f"  UI Automation: {len(els)} elements in active window"
              + ("" if els else " (empty is normal off-Windows or without pywinauto)"))
    try:
        import sounddevice as sd
        print("  microphone:", sd.query_devices(kind="input")["name"])
    except Exception as e:  # noqa: BLE001
        print("  microphone unavailable (text mode still works):", e)
    try:
        import pyautogui
        sz, pos = pyautogui.size(), pyautogui.position()
        print(f"  mouse & keyboard OK: screen {sz.width}x{sz.height}, cursor ({pos.x},{pos.y}), {len(pyautogui.KEYBOARD_KEYS)} keys")
    except Exception as e:  # noqa: BLE001
        print("  mouse & keyboard FAILED:", e)
        ok = False
    try:
        from pynput import keyboard
        ls = keyboard.Listener(on_press=lambda _k: None)
        ls.start()
        ls.stop()
        print("  hotkeys & PTT listener OK")
    except Exception as e:  # noqa: BLE001
        print("  hotkeys & PTT listener unavailable:", e)
    return 0 if ok else 1


def main(argv=None) -> int:
    _dpi_awareness()
    ap = argparse.ArgumentParser(prog="stratos", description="STRATOS — Voice-driven desktop AI agent")
    ap.add_argument("--config", default=None, help="path to config.yaml")
    ap.add_argument("--check", action="store_true", help="test LLM, screen, UIA, mouse/keyboard and mic, then exit")
    ap.add_argument("--dry-run", action="store_true", help="plan and log actions without touching the desktop")
    ap.add_argument("--mode", choices=["drive", "guide", "dry-run"], default=None,
                    help="operating mode: drive (act), guide (draw/explain only), or dry-run")
    ap.add_argument("--no-voice", action="store_true", help="text/HUD input only")
    ap.add_argument("--no-hud", action="store_true", help="console instead of the HUD window")
    ap.add_argument("--goal", default=None, help="run one goal and exit")
    ap.add_argument("--replay", action="store_true", help="print timing breakdown of the latest recorded run")
    ap.add_argument("--notes", action="store_true", help="list saved per-app notes")
    ap.add_argument("--note-add", nargs=2, metavar=("APP", "TEXT"), help="save a preference note for an app")
    ap.add_argument("--note-remove", metavar="APP", help="remove all saved notes for an app")
    ap.add_argument("--macros", action="store_true", help="list saved voice/text macros")
    ap.add_argument("--mcp", action="store_true", help="run as a stdio MCP server for external AI agents")
    args = ap.parse_args(argv)

    if args.replay:
        from .telemetry import format_replay
        print(format_replay())
        return 0

    if args.macros:
        from .macros import MacroStore
        all_m = MacroStore().all()
        if not all_m:
            print("No macros saved.")
        for k, steps in all_m.items():
            print(f"{k}: {', '.join(steps)}")
        return 0

    from .app_notes import AppNotes
    notes = AppNotes()
    if args.notes:
        all_notes = notes.all()
        if not all_notes:
            print("No per-app notes saved.")
        for app, lines in all_notes.items():
            print(f"{app}:")
            for ln in lines:
                print(f"  - {ln}")
        return 0
    if args.note_add:
        stored, lines = notes.add(args.note_add[0], args.note_add[1])
        print(f"Saved note for {stored} ({len(lines)} total).")
        return 0
    if args.note_remove:
        removed = notes.remove(args.note_remove)
        print(f"Removed notes for {removed}." if removed else f"No notes found for {args.note_remove!r}.")
        return 0

    from .config import load_config
    from .llm import LLMClient

    cfg = load_config(args.config)
    mode = args.mode or ("dry-run" if args.dry_run else str(getattr(cfg.agent, "mode", "drive")))
    cfg.agent["mode"] = mode
    dry_run = bool(args.dry_run or mode == "dry-run")

    llm = LLMClient(cfg.llm)
    if args.check:
        return run_check(cfg, llm)

    from .actions import Executor
    from .agent import Agent
    from .confirm import InteractionGate
    from .controller import Controller, apply_wake_word
    from .safety import SafetyPolicy
    from .screen import Screen
    from .ui import ConsoleUI, HUD, NullUI
    from .uia import UIA, active_window_title
    from .voice import Speaker

    screen = Screen(cfg)
    speaker = Speaker(cfg)
    policy = SafetyPolicy(cfg)
    uia = UIA(cfg) if cfg.agent.use_uia else None
    holder: dict = {}
    gate: InteractionGate

    if args.mcp:
        from .mcp_server import serve_stdio
        ui = NullUI()
        executor = Executor(cfg, screen, speaker, dry_run=dry_run)
        gate = InteractionGate(ui, speaker, cfg.safety.confirm_timeout)
        agent = Agent(cfg, llm, screen, executor, policy, gate, speaker, ui, uia, app_notes=notes)
        return serve_stdio(agent, screen, uia, active_window_title)

    if args.goal:                                   # one-shot, console-only
        ui = ConsoleUI()
        executor = Executor(cfg, screen, speaker, dry_run=dry_run)
        gate = InteractionGate(ui, speaker, cfg.safety.confirm_timeout)
        agent = Agent(cfg, llm, screen, executor, policy, gate, speaker, ui, uia, app_notes=notes)
        res = agent.run(args.goal)
        print(f"{res.status}: {res.summary}")
        return 0 if res.status == "done" else 1

    if args.no_hud:
        ui = ConsoleUI()
    else:
        init_voice = "muted" if args.no_voice else ("ptt" if cfg.stt.mode == "push_to_talk" else "auto")
        ui = HUD(
            on_submit=lambda t: holder["c"].submit(t),
            on_stop=lambda: holder["c"].stop(),
            on_yes=lambda: gate.resolve(True),
            on_no=lambda: gate.resolve(False),
            initial_mode=mode,
            on_mode=lambda m: holder["a"].set_mode(m) if "a" in holder else None,
            initial_voice=init_voice,
            on_voice_mode=lambda vm: holder["v"].set_voice_mode(vm) if "v" in holder else None,
        )
    executor = Executor(cfg, screen, speaker, dry_run=dry_run, overlay=getattr(ui, "overlay", None))
    gate = InteractionGate(ui, speaker, cfg.safety.confirm_timeout)
    agent = Agent(cfg, llm, screen, executor, policy, gate, speaker, ui, uia, app_notes=notes)
    holder["a"] = agent
    ctrl = Controller(agent, gate, ui, speaker)
    holder["c"] = ctrl

    try:  # global kill, summon & double-Esc abort (Skydive-style)
        from pynput import keyboard

        hotkeys = {cfg.safety.kill_hotkey: ctrl.stop}
        summon = getattr(cfg.safety, "summon_hotkey", None)
        if summon and hasattr(ui, "summon"):
            hotkeys[summon] = ui.summon
        keyboard.GlobalHotKeys(hotkeys).start()
        ui.log(f"kill: {cfg.safety.kill_hotkey}" + (f" | summon: {summon}" if summon in hotkeys else ""))

        if getattr(cfg.safety, "double_esc_abort", True):
            last_esc = [0.0]

            def on_esc_release(k):
                if k == keyboard.Key.esc:
                    now = time.monotonic()
                    if now - last_esc[0] <= 0.45:
                        last_esc[0] = 0.0
                        if hasattr(ui, "overlay"):
                            ui.overlay.clear()
                        ctrl.stop()
                    else:
                        last_esc[0] = now

            keyboard.Listener(on_release=on_esc_release, daemon=True).start()
    except Exception as e:  # noqa: BLE001
        ui.log(f"kill hotkey unavailable: {e}")

    if not args.no_voice:
        try:
            from .voice import VoiceInput

            def on_voice(text: str) -> None:
                v = holder.get("v")
                is_auto = (v.voice_mode == "auto") if v else (cfg.stt.mode == "always_on")
                cmd = apply_wake_word(text, cfg.stt.wake_word) if is_auto else text
                if cmd:
                    ctrl.submit(cmd)

            voice = VoiceInput(cfg, on_voice, speaker, ui)
            holder["v"] = voice
            voice.start()
            how = f"hold {cfg.stt.ptt_key.upper()} and speak" if cfg.stt.mode == "push_to_talk" else "just speak"
            ui.log(f"voice ready: {how}")
        except Exception as e:  # noqa: BLE001
            ui.log(f"voice unavailable ({type(e).__name__}: {e}); text input only")

    if args.no_hud:                                  # console: lines from stdin
        def read_stdin():
            for line in sys.stdin:
                ctrl.submit(line)
        threading.Thread(target=read_stdin, daemon=True).start()
        print("STRATOS ready. Type a command (y/n answers prompts, 'stop' aborts), Ctrl+C quits.")
        ui.mainloop()
        return 0

    tray = None
    try:
        from .tray import TrayIcon

        def set_mode_from_tray(m: str) -> None:
            agent.set_mode(m)
            ui.set_mode_display(m)

        def set_voice_from_tray(vm: str) -> None:
            if "v" in holder:
                holder["v"].set_voice_mode(vm)
            ui.set_voice_display(vm)

        tray = TrayIcon(
            on_summon=ui.summon,
            on_hide=ui.hide,
            on_stop=ctrl.stop,
            on_mode=set_mode_from_tray,
            on_voice_mode=set_voice_from_tray,
            on_exit=ui.quit,
        )
        tray.start()
    except Exception:
        tray = None

    try:
        ui.mainloop()
    finally:
        if tray:
            tray.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
