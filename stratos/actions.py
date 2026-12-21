"""Executes model actions on the real desktop (pyautogui). Lazy-imports so tests run headless."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass

from .overlay import NullOverlay
from .safety import clean_url
from .uia import focus_target_window


@dataclass
class Result:
    ok: bool
    note: str = ""
    fatal: bool = False   # failsafe tripped: abort the whole run


KEY_ALIASES = {
    "control": "ctrl", "return": "enter", "escape": "esc", "windows": "win", "super": "win",
    "win_l": "win", "lwin": "win", "super_l": "win", "rwin": "winright",
    "del": "delete", "pgdn": "pagedown", "pgup": "pageup", "spacebar": "space",
    "cmd": "command", "option": "alt", "arrowup": "up", "arrowdown": "down",
    "arrowleft": "left", "arrowright": "right",
    "volup": "volumeup", "voldown": "volumedown", "mute": "volumemute",
    "playpause": "playpause", "nexttrack": "nexttrack", "prevtrack": "prevtrack",
    "prtsc": "printscreen",
    "minus": "-", "plus": "+", "equal": "=", "equals": "=",
    "slash": "/", "backslash": "\\", "comma": ",", "period": ".", "dot": ".", "semicolon": ";",
}
SAFE_APP = re.compile(r"^[\w .+\-():]{1,80}$")

WIN_FOLDERS = {
    "downloads": "Downloads",
    "documents": "Documents",
    "desktop": "Desktop",
    "pictures": "Pictures",
    "photos": "Pictures",
    "music": "Music",
    "videos": "Videos",
    "home": ".",
}

WIN_APP_ALIASES = {
    "calculator": "calc",
    "calc": "calc",
    "notepad": "notepad",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "brave": "brave",
    "firefox": "firefox",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "file explorer": "explorer",
    "explorer": "explorer",
    "terminal": "wt",
    "windows terminal": "wt",
    "command prompt": "cmd",
    "cmd": "cmd",
    "powershell": "powershell",
    "task manager": "taskmgr",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "paint": "mspaint",
    "snipping tool": "snippingtool",
    "control panel": "control",
    "wordpad": "write",
}


def _find_win_app_path(exe_name: str) -> str | None:
    """Look up a real .exe in PATH or Windows Registry App Paths (avoids .cmd/.bat shims)."""
    base = exe_name if exe_name.lower().endswith(".exe") else f"{exe_name}.exe"
    found = shutil.which(base)
    if found and found.lower().endswith(".exe"):
        return found
    if sys.platform != "win32":
        return shutil.which(exe_name)
    try:
        import winreg

        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (
                rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{base}",
                rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{base}",
            ):
                try:
                    with winreg.OpenKey(root, sub) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val and os.path.exists(str(val).strip('"')):
                            return str(val).strip('"')
                except OSError:
                    continue
    except Exception:
        pass
    return None


def _load_win_start_apps() -> list[tuple[str, str]]:
    """Return [(lowercase_name, AppID)] from Windows Start menu / Store apps."""
    if sys.platform != "win32":
        return []
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode != 0 or not r.stdout.strip():
            return []
        data = json.loads(r.stdout)
        if isinstance(data, dict):
            data = [data]
        out: list[tuple[str, str]] = []
        for item in data:
            name = str(item.get("Name") or "").strip()
            aid = str(item.get("AppID") or "").strip()
            if name and aid:
                out.append((name.lower(), aid))
        return out
    except Exception:
        return []


class Executor:
    def __init__(self, cfg, screen, speaker=None, dry_run: bool = False, overlay=None):
        self.cfg = cfg
        self.screen = screen
        self.speaker = speaker
        self.dry_run = dry_run
        self.overlay = overlay or NullOverlay()
        self.move_dur = float(cfg.agent.mouse_speed)
        self.visual_overlay = bool(getattr(cfg.agent, "visual_overlay", True))
        self.last_cursor: tuple[int, int] | None = None
        self.last_scroll: tuple[float, int] | None = None
        self._pg = None
        self._start_apps: list[tuple[str, str]] | None = None
        self._apps_lock = threading.Lock()
        if sys.platform == "win32" and not dry_run:
            threading.Thread(target=self._warm_start_apps, daemon=True).start()

    def _warm_start_apps(self) -> None:
        apps = _load_win_start_apps()
        with self._apps_lock:
            if self._start_apps is None:
                self._start_apps = apps

    def _get_start_apps(self) -> list[tuple[str, str]]:
        with self._apps_lock:
            if self._start_apps is not None:
                return self._start_apps
        apps = _load_win_start_apps()
        with self._apps_lock:
            self._start_apps = apps
        return apps

    def _match_start_app(self, query: str) -> tuple[str, str] | None:
        q = query.strip().lower()
        apps = self._get_start_apps()
        for name, aid in apps:
            if name == q:
                return name, aid
        for name, aid in apps:
            if name.startswith(q):
                return name, aid
        for name, aid in apps:
            if q in name:
                return name, aid
        return None

    def pg(self):
        if self._pg is None:
            import pyautogui

            pyautogui.FAILSAFE = True   # slam the mouse into a screen corner to abort
            pyautogui.PAUSE = 0.02
            self._pg = pyautogui
        return self._pg

    # ---- dispatch ------------------------------------------------------
    def run(self, act: dict, elements: dict | None = None) -> Result:
        name = str(act.get("a", "")).lower()
        fn = getattr(self, f"do_{name}", None)
        if fn is None:
            return Result(False, f"unknown action '{name}'")
        if self.dry_run:
            return Result(True, "[dry-run] " + json.dumps(act, separators=(",", ":"))[:120])
        try:
            return fn(act, elements or {})
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "FailSafeException":
                return Result(False, "pyautogui failsafe triggered (mouse in corner)", fatal=True)
            return Result(False, f"{name} failed: {type(e).__name__}: {e}")

    # ---- helpers -------------------------------------------------------
    @staticmethod
    def _norm_point(act: dict, elements: dict, xk="x", yk="y", elk="el"):
        if act.get(elk) is not None:
            e = elements.get(int(act[elk]))
            if not e:
                raise ValueError(f"unknown element id {act[elk]}")
            nx, ny = e["nx"], e["ny"]
        elif "at" in act:
            nx, ny = act["at"]
        else:
            nx, ny = act[xk], act[yk]
        nx, ny = float(nx), float(ny)
        if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
            raise ValueError(f"coordinates out of range: ({nx},{ny})")
        return nx, ny

    def _xy(self, act: dict, elements: dict, **kw):
        x, y = self.screen.to_screen(*self._norm_point(act, elements, **kw))
        m = getattr(self.screen, "mon", None)
        if m and m.get("width", 0) > 6 and m.get("height", 0) > 6:
            x = max(m["left"] + 2, min(x, m["left"] + m["width"] - 3))
            y = max(m["top"] + 2, min(y, m["top"] + m["height"] - 3))
        return x, y

    def _norm_key(self, k: str) -> str:
        k = k.strip().lower()
        return KEY_ALIASES.get(k, k)

    def _pulse(self, x: int, y: int, label: str = "") -> None:
        if self.visual_overlay:
            self.overlay.pulse(x, y, label=label)

    # ---- mouse ---------------------------------------------------------
    def _click(self, act, elements, button="left", clicks=1) -> Result:
        x, y = self._xy(act, elements)
        button = str(act.get("button", button))
        clicks = max(1, min(int(act.get("clicks", clicks)), 3))
        self._pulse(x, y)
        self.pg().click(x, y, clicks=clicks, button=button, duration=self.move_dur)
        self.last_cursor = (x, y)
        return Result(True, f"{button} click x{clicks} at ({x},{y})")

    def do_click(self, act, el):
        return self._click(act, el)

    def do_double_click(self, act, el):
        return self._click(act, el, clicks=2)

    def do_right_click(self, act, el):
        return self._click(act, el, button="right")

    def do_move(self, act, el):
        x, y = self._xy(act, el)
        self._pulse(x, y)
        self.pg().moveTo(x, y, duration=self.move_dur)
        self.last_cursor = (x, y)
        return Result(True, f"moved to ({x},{y})")

    def do_drag(self, act, el):
        x1, y1 = self.screen.to_screen(*self._norm_point(act, el, "x1", "y1", "el1"))
        x2, y2 = self.screen.to_screen(*self._norm_point(act, el, "x2", "y2", "el2"))
        pg = self.pg()
        self._pulse(x1, y1)
        pg.moveTo(x1, y1, duration=self.move_dur)
        pg.dragTo(x2, y2, duration=0.4, button="left")
        self._pulse(x2, y2)
        self.last_cursor = (x2, y2)
        return Result(True, f"dragged ({x1},{y1})->({x2},{y2})")

    def do_scroll(self, act, el):
        focus_target_window()
        pg = self.pg()
        if act.get("x") is not None or act.get("el") is not None:
            x, y = self._xy(act, el)
            pg.moveTo(x, y, duration=self.move_dur)
            self.last_cursor = (x, y)
        dy = max(-30, min(30, int(act.get("dy", 0))))
        dx = max(-30, min(30, int(act.get("dx", 0))))
        if dy:
            pg.scroll(-dy)          # model: positive = down; pyautogui: positive = up
            self.last_scroll = (time.monotonic(), dy)
        if dx:
            pg.hscroll(dx)
        return Result(True, f"scrolled dy={dy} dx={dx}")

    # ---- visual annotations (Skydive-style guidance) -------------------
    def do_highlight(self, act, el):
        x, y = self._xy(act, el)
        box = None
        if act.get("el") is not None and int(act["el"]) in el:
            b = el[int(act["el"])].get("box")
            if b:
                x1, y1 = self.screen.to_screen(b[0], b[1])
                x2, y2 = self.screen.to_screen(b[2], b[3])
                box = (x1, y1, x2, y2)
        label = str(act.get("label") or act.get("text") or "")
        duration = float(act.get("duration", 6.0))
        color = str(act.get("color", "#38bdf8"))
        self.overlay.annotate(
            x, y, label=label, box=box, color=color, duration=duration,
            item_id=act.get("id"), keep=bool(act.get("keep", False)),
        )
        return Result(True, f"highlighted ({x},{y}) {label}".strip())

    def do_annotate(self, act, el):
        return self.do_highlight(act, el)

    def do_circle(self, act, el):
        x, y = self._xy(act, el)
        r = int(act.get("r", 32))
        label = str(act.get("label") or "")
        self.overlay.circle(
            x, y, r=r, label=label, color=str(act.get("color", "#38bdf8")),
            duration=float(act.get("duration", 6.0)), item_id=act.get("id"), keep=bool(act.get("keep", False)),
        )
        return Result(True, f"circled ({x},{y}) {label}".strip())

    def do_arrow(self, act, el):
        if act.get("el") is not None:
            x2, y2 = self._xy(act, el)
            x1 = max(20, x2 - 90)
            y1 = max(64, y2 - 70)
        else:
            x1, y1 = self._xy(act, el, xk="x1", yk="y1", elk="el1")
            x2, y2 = self._xy(act, el, xk="x2", yk="y2", elk="el2")
        label = str(act.get("label") or "")
        self.overlay.arrow(
            x1, y1, x2, y2, label=label, color=str(act.get("color", "#38bdf8")),
            duration=float(act.get("duration", 6.0)), item_id=act.get("id"), keep=bool(act.get("keep", False)),
        )
        return Result(True, f"arrow ({x1},{y1})->({x2},{y2}) {label}".strip())

    def do_step(self, act, el):
        x, y = self._xy(act, el)
        num = int(act.get("n", act.get("step", 1)))
        label = str(act.get("label") or act.get("text") or "")
        self.overlay.step(
            num, x, y, label=label, color=str(act.get("color", "#a78bfa")),
            duration=float(act.get("duration", 8.0)), item_id=act.get("id"), keep=bool(act.get("keep", False)),
        )
        return Result(True, f"step {num} at ({x},{y}) {label}".strip())

    def do_card(self, act, el):
        x, y = self._xy(act, el) if (act.get("x") is not None or act.get("el") is not None) else (40, 76)
        text = str(act.get("text") or act.get("label") or "")
        self.overlay.card(
            x, y, text=text, color=str(act.get("color", "#38bdf8")),
            duration=float(act.get("duration", 10.0)), item_id=act.get("id"), keep=bool(act.get("keep", False)),
        )
        return Result(True, f"card shown ({len(text)} chars)")

    def do_answer(self, act, el):
        return self.do_card(act, el)

    def do_erase(self, act, el):
        iid = str(act.get("id") or "")
        if iid:
            self.overlay.erase(iid)
        return Result(True, f"erased {iid}")

    def do_clear_annotations(self, act, el):
        self.overlay.clear()
        return Result(True, "cleared annotations")

    def do_read_selection(self, act, el):
        from .selection import grab_selection

        text = grab_selection(prefer_clipboard_only=bool(act.get("clipboard_only", False)))
        if not text:
            return Result(False, "no selected or copied text found")
        if self.speaker:
            self.speaker.say(text[:800])
        self.overlay.card(40, 76, text[:350], color="#38bdf8", duration=8.0)
        return Result(True, f"read {len(text)} chars")

    # ---- keyboard ------------------------------------------------------
    def _paste(self, text: str) -> None:
        import pyperclip

        pg = self.pg()
        old = None
        try:
            old = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy(text)
        pg.hotkey("command" if sys.platform == "darwin" else "ctrl", "v")
        time.sleep(0.15)
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass

    def do_type(self, act, el):
        text = str(act.get("text", ""))
        if not text:
            return Result(False, "empty text")
        focus_target_window()
        text = text[:4000]
        pg = self.pg()
        if text.isascii() and "\n" not in text and len(text) <= 120:
            pg.write(text, interval=0.01)
        else:
            self._paste(text)
        if act.get("enter"):
            pg.press("enter")
        return Result(True, f"typed {len(text)} chars" + (" + Enter" if act.get("enter") else ""))

    def do_key(self, act, el):
        raw = act.get("keys") or act.get("key")
        if not raw:
            return Result(False, "no keys given")
        focus_target_window()
        parts = raw if isinstance(raw, list) else str(raw).split("+")
        keys = [self._norm_key(str(k)) for k in parts if str(k).strip()]
        pg = self.pg()
        bad = [k for k in keys if k not in pg.KEYBOARD_KEYS]
        if bad:
            return Result(False, f"unknown key(s): {bad}")
        times = max(1, min(int(act.get("times", 1)), 20))
        for _ in range(times):
            pg.press(keys[0]) if len(keys) == 1 else pg.hotkey(*keys)
        return Result(True, f"pressed {'+'.join(keys)}" + (f" x{times}" if times > 1 else ""))

    # ---- launch / system -----------------------------------------------
    def _launch_windows(self, app: str) -> Result:
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # type: ignore[attr-defined]
        except Exception:
            pass
        key = app.strip().lower()
        if key in WIN_FOLDERS:
            folder = os.path.expanduser("~") if WIN_FOLDERS[key] == "." else os.path.join(os.path.expanduser("~"), WIN_FOLDERS[key])
            if os.path.isdir(folder):
                os.startfile(folder)  # type: ignore[attr-defined]
                time.sleep(0.7)
                return Result(True, f"opened {folder}")
        target = WIN_APP_ALIASES.get(key, app.strip())

        if target.endswith(":") or "://" in target:
            os.startfile(target)  # type: ignore[attr-defined]
            time.sleep(0.8)
            return Result(True, f"launched {app}")

        exe = _find_win_app_path(target) or (_find_win_app_path(app.strip()) if target != app.strip() else None)
        if exe:
            subprocess.Popen([exe])
            time.sleep(0.8)
            return Result(True, f"launched {app} ({os.path.basename(exe)})")

        match = self._match_start_app(app) or (self._match_start_app(target) if target != app.strip() else None)
        if match:
            matched_name, app_id = match
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
            time.sleep(0.9)
            return Result(True, f"launched {matched_name}")

        # Fallback: Windows Start-menu search for apps outside PATH / StartApps cache
        pg = self.pg()
        pg.press("win")
        time.sleep(0.45)
        pg.write(app, interval=0.01)
        time.sleep(0.55)
        pg.press("enter")
        time.sleep(0.8)
        return Result(True, f"searched Start menu for {app}")

    def do_open(self, act, el):
        app = str(act.get("app", "")).strip()
        if not SAFE_APP.match(app):
            return Result(False, f"refusing app name {app!r}")
        if sys.platform == "win32":
            return self._launch_windows(app)
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-a", app])
            return Result(True, f"launched {app}")
        exe = shutil.which(app.lower())
        if exe:
            subprocess.Popen([exe])
            return Result(True, f"launched {app}")
        return Result(False, f"could not find {app}")

    def do_url(self, act, el):
        url = clean_url(act.get("url", ""))
        if not re.match(r"^(https?://|mailto:[^@\s]+@[^@\s]+)", url, re.I):
            return Result(False, "only http(s) and mailto URLs are allowed")
        webbrowser.open(url)
        time.sleep(0.7)
        return Result(True, f"opened {url}")

    def do_wait(self, act, el):
        s = max(0.0, min(float(act.get("s", 1)), 10.0))
        time.sleep(s)
        return Result(True, f"waited {s:.1f}s")

    def do_shell(self, act, el):
        cmd = str(act.get("cmd", ""))
        if not cmd:
            return Result(False, "empty command")
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=min(int(act.get("timeout", 20)), 60))
        out = (r.stdout + r.stderr).strip()[:1500]
        return Result(r.returncode == 0, f"exit {r.returncode}: {out}")
