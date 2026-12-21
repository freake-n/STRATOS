"""Transparent click-through full-screen visual overlay (Skydive-style pulses, drawings & answer cards)."""
from __future__ import annotations

import ctypes
import sys
import time

COLOR_NAMES = {
    "red": "#f43f5e",
    "orange": "#fb923c",
    "amber": "#f59e0b",
    "yellow": "#facc15",
    "green": "#22c55e",
    "emerald": "#34d399",
    "mint": "#2dd4bf",
    "teal": "#14b8a6",
    "cyan": "#38bdf8",
    "blue": "#60a5fa",
    "indigo": "#818cf8",
    "violet": "#a78bfa",
    "purple": "#c084fc",
    "pink": "#f472b6",
    "white": "#f8fafc",
}


def resolve_color(color: str | None, default: str = "#38bdf8") -> str:
    if not color:
        return default
    c = str(color).strip().lower()
    if c in COLOR_NAMES:
        return COLOR_NAMES[c]
    if c.startswith("#") and len(c) in (4, 7):
        return c
    return default


class NullOverlay:
    def pulse(self, x: int, y: int, label: str = "", color: str = "#34d399", duration: float = 0.85) -> None: ...
    def annotate(self, x: int, y: int, label: str = "", box=None, color: str = "#38bdf8",
                 duration: float = 6.0, item_id: str | None = None, keep: bool = False) -> None: ...
    def circle(self, x: int, y: int, r: int = 28, label: str = "", color: str = "#38bdf8",
               duration: float = 6.0, item_id: str | None = None, keep: bool = False) -> None: ...
    def arrow(self, x1: int, y1: int, x2: int, y2: int, label: str = "", color: str = "#38bdf8",
              duration: float = 6.0, item_id: str | None = None, keep: bool = False) -> None: ...
    def step(self, num: int, x: int, y: int, label: str = "", color: str = "#a78bfa",
             duration: float = 8.0, item_id: str | None = None, keep: bool = False) -> None: ...
    def card(self, x: int, y: int, text: str, color: str = "#38bdf8",
             duration: float = 10.0, item_id: str | None = None, keep: bool = False) -> None: ...
    def erase(self, item_id: str) -> None: ...
    def clear(self) -> None: ...


class ScreenOverlay:
    """Full-screen click-through Tk Toplevel for click ripples, arrows, circles, steps, and answer cards."""

    CHROMA = "#010203"

    def __init__(self, root, post_fn):
        import tkinter as tk

        self._tk = tk
        self._post = post_fn
        self._items: list[dict] = []

        self.win = win = tk.Toplevel(root)
        win.title("STRATOS Overlay")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        if sys.platform == "win32":
            try:
                win.attributes("-transparentcolor", self.CHROMA)
            except tk.TclError:
                pass
        win.configure(bg=self.CHROMA)

        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        win.geometry(f"{sw}x{sh}+0+0")
        self._canvas = tk.Canvas(
            win, width=sw, height=sh, bg=self.CHROMA, highlightthickness=0, bd=0,
        )
        self._canvas.pack(fill="both", expand=True)
        win.update_idletasks()
        self._make_click_through()
        win.withdraw()
        win.after(50, self._tick)

    def _make_click_through(self) -> None:
        if sys.platform != "win32":
            return
        try:
            u = ctypes.windll.user32  # type: ignore[attr-defined]
            hwnd = u.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            get_long = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            set_long = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            style = get_long(hwnd, GWL_EXSTYLE)
            set_long(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        except Exception:
            pass

    def _add_item(self, item: dict) -> None:
        def f():
            self._ensure_shown()
            iid = item.get("id")
            if iid:
                self._items = [it for it in self._items if it.get("id") != iid]
            self._items.append(item)
        self._post(f)

    def pulse(self, x: int, y: int, label: str = "", color: str = "#34d399", duration: float = 0.85) -> None:
        now = time.time()
        self._add_item({
            "kind": "pulse", "x": int(x), "y": int(y),
            "label": str(label or "")[:80], "color": resolve_color(color, "#34d399"),
            "start": now, "end": now + max(0.25, float(duration)),
        })

    def annotate(self, x: int, y: int, label: str = "", box=None, color: str = "#38bdf8",
                 duration: float = 6.0, item_id: str | None = None, keep: bool = False) -> None:
        now = time.time()
        self._add_item({
            "kind": "annotate", "id": item_id, "x": int(x), "y": int(y), "box": box,
            "label": str(label or "")[:100], "color": resolve_color(color, "#38bdf8"),
            "start": now, "end": None if keep else now + max(1.0, min(float(duration), 30.0)),
        })

    def circle(self, x: int, y: int, r: int = 28, label: str = "", color: str = "#38bdf8",
               duration: float = 6.0, item_id: str | None = None, keep: bool = False) -> None:
        now = time.time()
        self._add_item({
            "kind": "circle", "id": item_id, "x": int(x), "y": int(y), "r": max(8, min(int(r), 240)),
            "label": str(label or "")[:100], "color": resolve_color(color, "#38bdf8"),
            "start": now, "end": None if keep else now + max(1.0, min(float(duration), 30.0)),
        })

    def arrow(self, x1: int, y1: int, x2: int, y2: int, label: str = "", color: str = "#38bdf8",
              duration: float = 6.0, item_id: str | None = None, keep: bool = False) -> None:
        now = time.time()
        self._add_item({
            "kind": "arrow", "id": item_id, "x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2),
            "label": str(label or "")[:100], "color": resolve_color(color, "#38bdf8"),
            "start": now, "end": None if keep else now + max(1.0, min(float(duration), 30.0)),
        })

    def step(self, num: int, x: int, y: int, label: str = "", color: str = "#a78bfa",
             duration: float = 8.0, item_id: str | None = None, keep: bool = False) -> None:
        now = time.time()
        self._add_item({
            "kind": "step", "id": item_id, "num": max(1, min(int(num), 99)),
            "x": int(x), "y": int(y), "label": str(label or "")[:100],
            "color": resolve_color(color, "#a78bfa"),
            "start": now, "end": None if keep else now + max(1.0, min(float(duration), 30.0)),
        })

    def card(self, x: int, y: int, text: str, color: str = "#38bdf8",
             duration: float = 10.0, item_id: str | None = None, keep: bool = False) -> None:
        now = time.time()
        self._add_item({
            "kind": "card", "id": item_id, "x": int(x), "y": int(y),
            "text": str(text or "")[:800], "color": resolve_color(color, "#38bdf8"),
            "start": now, "end": None if keep else now + max(2.0, min(float(duration), 45.0)),
        })

    def erase(self, item_id: str) -> None:
        def f():
            self._items = [it for it in self._items if it.get("id") != item_id]
        self._post(f)

    def clear(self) -> None:
        def f():
            self._items.clear()
            self._canvas.delete("all")
            self.win.withdraw()
        self._post(f)

    def _ensure_shown(self) -> None:
        if self.win.state() == "withdrawn":
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self._make_click_through()

    def _tick(self) -> None:
        now = time.time()
        c = self._canvas
        if not self._items:
            if self.win.state() != "withdrawn":
                c.delete("all")
                self.win.withdraw()
            self.win.after(60, self._tick)
            return

        c.delete("all")
        alive: list[dict] = []
        for it in self._items:
            if it["end"] is not None and now >= it["end"]:
                continue
            alive.append(it)
            kind, col = it["kind"], it["color"]
            if kind == "pulse":
                x, y = it["x"], it["y"]
                t = (now - it["start"]) / max(0.01, it["end"] - it["start"])
                r = 10 + 24 * t
                c.create_oval(x - r, y - r, x + r, y + r, outline=col, width=3)
                c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=col, outline="")
                if it["label"]:
                    self._pill_label(x + 18, y - 24, it["label"], col)
            elif kind == "annotate":
                x, y = it["x"], it["y"]
                if it["box"]:
                    x1, y1, x2, y2 = it["box"]
                    c.create_rectangle(x1 - 5, y1 - 5, x2 + 5, y2 + 5, outline=col, width=3)
                    lx, ly = x1, max(16, y1 - 32)
                else:
                    c.create_oval(x - 24, y - 24, x + 24, y + 24, outline=col, width=3)
                    c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=col, outline="")
                    lx, ly = x + 28, max(16, y - 16)
                if it["label"]:
                    self._pill_label(lx, ly, it["label"], col)
            elif kind == "circle":
                x, y, r = it["x"], it["y"], it["r"]
                c.create_oval(x - r, y - r, x + r, y + r, outline=col, width=3)
                if it["label"]:
                    self._pill_label(x + r + 8, max(16, y - 14), it["label"], col)
            elif kind == "arrow":
                x1, y1, x2, y2 = it["x1"], it["y1"], it["x2"], it["y2"]
                c.create_line(x1, y1, x2, y2, fill=col, width=3.5, arrow="last", arrowshape=(14, 18, 6))
                if it["label"]:
                    self._pill_label(x1, max(16, y1 - 28), it["label"], col)
            elif kind == "step":
                x, y, num = it["x"], it["y"], it["num"]
                c.create_oval(x - 14, y - 14, x + 14, y + 14, fill=col, outline="#0b101b", width=2)
                c.create_text(x, y, text=str(num), fill="#0b101b", font=("Segoe UI", 10, "bold"))
                if it["label"]:
                    self._pill_label(x + 20, max(16, y - 13), it["label"], col)
            elif kind == "card":
                self._draw_card(it["x"], it["y"], it["text"], col)
        self._items = alive
        self.win.after(40, self._tick)

    def _pill_label(self, x: int, y: int, text: str, border: str) -> None:
        c = self._canvas
        sw = self.win.winfo_screenwidth()
        w = max(80, min(360, len(text) * 7 + 22))
        x = max(8, min(x, sw - w - 8))
        y = max(8, y)
        c.create_rectangle(x, y, x + w, y + 26, fill="#0b101b", outline=border, width=2)
        c.create_text(x + 10, y + 13, text=text, anchor="w", fill="#e6edf7", font=("Segoe UI", 9, "bold"))

    def _draw_card(self, x: int, y: int, text: str, border: str) -> None:
        c = self._canvas
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        lines = [ln[:64] for ln in text.splitlines()][:12] or [text[:64]]
        w = max(200, min(440, max(len(ln) for ln in lines) * 7 + 28))
        h = max(46, len(lines) * 18 + 20)
        x = max(12, min(x, sw - w - 12))
        y = max(64, min(y, sh - h - 12))
        c.create_rectangle(x, y, x + w, y + h, fill="#0b101b", outline=border, width=2)
        c.create_text(x + 14, y + 12, text="\n".join(lines), anchor="nw", fill="#e6edf7",
                      font=("Segoe UI", 9), width=w - 28)
