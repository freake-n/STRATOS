"""Optional Windows UI Automation: numbered list of clickable elements in the active window.

Gives the model exact click targets (more reliable than pixel guessing, especially for small
local vision models). Best-effort: returns [] on any failure or on non-Windows platforms.
"""
from __future__ import annotations

import ctypes
import sys
import time

INTERACTIVE = {
    "Button", "Edit", "MenuItem", "ListItem", "TabItem", "CheckBox", "Hyperlink",
    "ComboBox", "RadioButton", "TreeItem", "SplitButton",
}
_SKIP_TITLES = {"STRATOS", "STRATOS Overlay", "STRATOS", "STRATOS Overlay", "Program Manager", "Windows Input Experience"}


def _window_title(hwnd: int) -> str:
    u = ctypes.windll.user32  # type: ignore[attr-defined]
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _is_cloaked(hwnd: int) -> bool:
    try:
        cloaked = ctypes.c_int(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(  # type: ignore[attr-defined]
            hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _foreground_hwnd() -> int:
    u = ctypes.windll.user32  # type: ignore[attr-defined]
    fg = int(u.GetForegroundWindow())
    if fg:
        title = _window_title(fg).strip()
        if title and title not in _SKIP_TITLES:
            return fg
    # If STRATOS pill has focus, walk Z-order to find the real user window underneath.
    h = u.GetTopWindow(0)
    while h:
        if u.IsWindowVisible(h) and not u.IsIconic(h) and not _is_cloaked(h):
            title = _window_title(h).strip()
            if title and title not in _SKIP_TITLES:
                return int(h)
        h = u.GetWindow(h, 2)  # GW_HWNDNEXT
    return fg


def active_window_title() -> str:
    if sys.platform != "win32":
        return ""
    try:
        h = _foreground_hwnd()
        return _window_title(h) if h else ""
    except Exception:
        return ""


def focus_target_window() -> bool:
    """If STRATOS owns foreground focus, hand focus back to the underlying user window."""
    if sys.platform != "win32":
        return False
    try:
        u = ctypes.windll.user32  # type: ignore[attr-defined]
        fg = int(u.GetForegroundWindow())
        fg_title = _window_title(fg).strip() if fg else ""
        if fg_title and fg_title not in _SKIP_TITLES:
            return True
        target = _foreground_hwnd()
        if target and target != fg:
            u.AllowSetForegroundWindow(-1)
            return bool(u.SetForegroundWindow(target))
    except Exception:
        return False
    return False


class UIA:
    def __init__(self, cfg):
        self.max = int(cfg.agent.uia_max_elements)
        self.budget = float(cfg.agent.uia_budget_s)
        self.ok = sys.platform == "win32"

    def snapshot(self, screen) -> list[dict]:
        if not self.ok:
            return []
        try:
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_element_info import UIAElementInfo
        except Exception:
            self.ok = False
            return []
        out: list[dict] = []
        seen: set = set()
        deadline = time.time() + self.budget
        try:
            hwnd = _foreground_hwnd()
            if not hwnd:
                return []
            root = UIAWrapper(UIAElementInfo(handle_or_elem=hwnd))
            for d in root.iter_descendants():
                if time.time() > deadline or len(out) >= self.max:
                    break
                try:
                    info = d.element_info
                    ctype = info.control_type
                    name = (info.name or "").strip()
                    if ctype not in INTERACTIVE or not name:
                        continue
                    if not info.visible or not info.enabled:
                        continue
                    r = info.rectangle
                    if r.width() <= 2 or r.height() <= 2:
                        continue
                    norm = screen.from_screen((r.left + r.right) / 2, (r.top + r.bottom) / 2)
                    if norm is None:
                        continue
                    key = (ctype, name, round(norm[0] / 5), round(norm[1] / 5))
                    if key in seen:
                        continue
                    seen.add(key)
                    tl = screen.from_screen(r.left, r.top)
                    br = screen.from_screen(r.right, r.bottom)
                    is_pw = False
                    try:
                        is_pw = bool(getattr(info, "is_password", False))
                    except Exception:
                        pass
                    if not is_pw and any(w in name.lower() for w in ("password", "passcode", "pin")):
                        is_pw = True
                    item = {"type": ctype, "name": name[:60], "nx": norm[0], "ny": norm[1]}
                    if is_pw:
                        item["password"] = True
                    elif ctype in ("Edit", "ComboBox"):
                        try:
                            val = (d.legacy_properties().get("Value") or "").strip()
                            if val:
                                item["value"] = val[:80]
                        except Exception:
                            pass
                    if tl and br:
                        item["box"] = (tl[0], tl[1], br[0], br[1])
                    out.append(item)
                except Exception:
                    continue
        except Exception:
            return []
        out.sort(key=lambda e: (round(e["ny"] / 20), e["nx"]))
        for i, e in enumerate(out, 1):
            e["id"] = i
        return out
