"""User interfaces: a sleek top-dock floating pill HUD (tkinter), a console fallback, and a null UI."""
from __future__ import annotations

import math
import queue
import sys
import time

from .config import resource_path
from .overlay import NullOverlay, ScreenOverlay
from .uia import focus_target_window


class NullUI:
    def status(self, s): ...
    def log(self, s): ...
    def heard(self, s): ...
    def confirm_show(self, p): ...
    def confirm_hide(self): ...
    def mainloop(self): ...


class ConsoleUI:
    def status(self, s): print(f"[{s}]")
    def log(self, s): print("   " + s)
    def heard(self, s): print(f"> {s}")
    def confirm_show(self, p): print(f"?? {p}   (type y / n, or say yes / no)")
    def confirm_hide(self): ...

    def mainloop(self):
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass


def _rounded_rect_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list[float]:
    r = max(2.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]


class HUD:
    """Top-center floating Obsidian Aurora pill overlay with animated state orb and collapsible drawer."""

    CHROMA = "#010203"
    BG = "#0b101b"
    SURFACE = "#121a2b"
    SURFACE_ALT = "#192338"
    FG = "#e6edf7"
    DIM = "#7f8ea3"
    WARN_BG = "#2b1d08"
    WARN_FG = "#ffd580"
    PLACEHOLDER = "Hold F9 to speak, or type a command..."

    W = 574
    H_PILL = 46
    H_SUB = 70
    H_DRAWER = 234

    MODE_COLORS = {
        "drive": ("DRIVE", "#34d399"),
        "guide": ("GUIDE", "#a78bfa"),
        "dry-run": ("DRY", "#f59e0b"),
    }
    VOICE_COLORS = {
        "ptt": ("F9", "#38bdf8"),
        "auto": ("AUTO", "#22d3ee"),
        "muted": ("MUTE", "#64748b"),
    }

    STATE_STYLES = {
        "Idle": ("READY", "#38bdf8", "#1e293b"),
        "On it": ("START", "#34d399", "#134e4a"),
        "Looking": ("LOOK", "#34d399", "#115e59"),
        "Listening": ("LISTEN", "#22d3ee", "#0e7490"),
        "Transcribing": ("STT", "#a78bfa", "#4c1d95"),
        "Thinking": ("THINK", "#a78bfa", "#5b21b6"),
        "Acting": ("ACT", "#34d399", "#047857"),
        "Waiting for you": ("CONFIRM", "#f59e0b", "#92400e"),
        "Stopped": ("STOP", "#fb7185", "#881337"),
    }

    def __init__(self, on_submit, on_stop, on_yes, on_no, initial_mode: str = "drive",
                 on_mode=None, initial_voice: str = "ptt", on_voice_mode=None):
        import tkinter as tk

        self._tk = tk
        self._q: queue.Queue = queue.Queue()
        self._on_submit = on_submit
        self._on_stop = on_stop
        self._on_yes = on_yes
        self._on_no = on_no
        self._on_mode = on_mode
        self._on_voice_mode = on_voice_mode
        self._mode = initial_mode if initial_mode in self.MODE_COLORS else "drive"
        self._voice_mode = initial_voice if initial_voice in self.VOICE_COLORS else "ptt"
        self._state = "Idle"
        self._phase = 0.0
        self._mic_level = 0.0
        self._drawer_open = False
        self._confirm_open = False
        self._has_ticker = False
        self._has_placeholder = True
        self._drag = None

        self.root = root = tk.Tk()
        root.title("STRATOS")
        try:
            ico = resource_path("assets/stratos.ico")
            if ico.exists():
                root.iconbitmap(str(ico))
        except Exception:
            pass
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        if sys.platform == "win32":
            try:
                root.attributes("-transparentcolor", self.CHROMA)
            except tk.TclError:
                pass
        root.configure(bg=self.CHROMA)

        self._cur_h = self.H_PILL
        self._dock_top_center()

        # Outer rounded canvas shell
        self._shell = tk.Canvas(
            root, width=self.W, height=self.H_DRAWER, bg=self.CHROMA,
            highlightthickness=0, bd=0,
        )
        self._shell.place(x=0, y=0, width=self.W, height=self.H_DRAWER)
        self._bg_poly = self._shell.create_polygon(
            _rounded_rect_points(1, 1, self.W - 2, self._cur_h - 2, 22),
            smooth=True, splinesteps=24, fill=self.BG, outline="#1e293b", width=1.5,
        )

        # ---- Top Pill Bar (fixed 46px height) ----------------------------
        self._orb = tk.Canvas(
            root, width=28, height=28, bg=self.BG, highlightthickness=0, bd=0, cursor="hand2",
        )
        self._orb.place(x=12, y=9)

        self._badge = tk.Label(
            root, text="READY", bg=self.SURFACE, fg="#38bdf8",
            font=("Consolas", 8, "bold"), padx=6, pady=2, cursor="fleur",
        )
        self._badge.place(x=44, y=13)

        self._entry = tk.Entry(
            root, bg=self.SURFACE, fg=self.DIM, insertbackground="#38bdf8",
            relief="flat", bd=0, font=("Segoe UI", 9),
        )
        self._entry.place(x=102, y=11, width=262, height=24)
        self._entry.insert(0, self.PLACEHOLDER)
        self._entry.bind("<FocusIn>", self._clear_placeholder)
        self._entry.bind("<FocusOut>", self._restore_placeholder)
        self._entry.bind("<Return>", lambda _e: self._submit())
        self._entry.bind("<Escape>", lambda _e: self._on_stop())

        m_lbl, m_col = self.MODE_COLORS[self._mode]
        self._btn_mode = self._make_btn(m_lbl, self._cycle_mode, width=5, fg=m_col)
        self._btn_mode.place(x=370, y=11, width=50, height=24)

        v_lbl, v_col = self.VOICE_COLORS[self._voice_mode]
        self._btn_voice = self._make_btn(v_lbl, self._cycle_voice_mode, width=4, fg=v_col)
        self._btn_voice.place(x=424, y=11, width=46, height=24)

        self._btn_drawer = self._make_btn("▾", self._toggle_drawer, width=2, fg=self.DIM)
        self._btn_drawer.place(x=474, y=11, width=26, height=24)

        self._btn_stop = self._make_btn("■", self._stop_click, width=2, fg="#fb7185")
        self._btn_stop.place(x=504, y=11, width=26, height=24)

        self._btn_close = self._make_btn("×", self._close, width=2, fg=self.DIM)
        self._btn_close.place(x=534, y=11, width=24, height=24)

        # ---- Mini Ticker Strip (shown while active or after heard) -------
        self._ticker_var = tk.StringVar(value="")
        self._ticker = tk.Label(
            root, textvariable=self._ticker_var, bg=self.BG, fg=self.DIM,
            anchor="w", font=("Segoe UI", 8),
        )

        # ---- Collapsible Log Drawer --------------------------------------
        self._log = tk.Text(
            root, bg=self.SURFACE, fg=self.DIM, bd=0, wrap="word",
            state="disabled", font=("Consolas", 8), padx=8, pady=6,
            highlightthickness=0,
        )

        # ---- Inline Confirmation Bar -------------------------------------
        self._confirm = tk.Frame(root, bg=self.WARN_BG, highlightthickness=1, highlightbackground="#f59e0b")
        self._confirm_lbl = tk.Label(
            self._confirm, bg=self.WARN_BG, fg=self.WARN_FG,
            wraplength=self.W - 140, justify="left", anchor="w", font=("Segoe UI", 8, "bold"),
        )
        self._confirm_lbl.pack(side="left", fill="both", expand=True, padx=(8, 6), pady=6)
        tk.Button(
            self._confirm, text="Yes", width=5, command=self._yes_click, takefocus=0,
            bg="#059669", fg="#ffffff", activebackground="#10b981", activeforeground="#ffffff",
            relief="flat", bd=0, font=("Segoe UI", 8, "bold"), cursor="hand2",
        ).pack(side="right", padx=(2, 6), pady=6)
        tk.Button(
            self._confirm, text="No", width=5, command=self._no_click, takefocus=0,
            bg="#991b1b", fg="#ffffff", activebackground="#dc2626", activeforeground="#ffffff",
            relief="flat", bd=0, font=("Segoe UI", 8, "bold"), cursor="hand2",
        ).pack(side="right", padx=2, pady=6)

        # Dragging & snap-to-top-center
        for widget in (self._shell, self._badge):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._on_drag)
            widget.bind("<Double-Button-1>", lambda _e: self._dock_top_center())
        self._orb.bind("<Double-Button-1>", lambda _e: self._dock_top_center())
        self._orb.bind("<Button-1>", lambda _e: self._toggle_drawer())

        root.protocol("WM_DELETE_WINDOW", self._close)
        try:
            self.overlay = ScreenOverlay(root, self._post)
        except Exception:
            self.overlay = NullOverlay()
        root.after(40, self._pump)
        root.after(60, self._animate)

    # ---- button & placeholder helpers -----------------------------------
    def _make_btn(self, text: str, cmd, width: int = 2, fg: str = "#7f8ea3"):
        tk = self._tk
        btn = tk.Button(
            self.root, text=text, command=cmd, width=width, takefocus=0,
            bg=self.SURFACE, fg=fg, activebackground=self.SURFACE_ALT, activeforeground=self.FG,
            relief="flat", bd=0, font=("Segoe UI", 9, "bold"), cursor="hand2",
        )
        btn.bind("<Enter>", lambda _e: btn.configure(bg=self.SURFACE_ALT))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=self.SURFACE))
        return btn

    def _clear_placeholder(self, _e=None):
        if self._has_placeholder:
            self._entry.delete(0, "end")
            self._entry.configure(fg=self.FG)
            self._has_placeholder = False

    def _restore_placeholder(self, _e=None):
        if not self._entry.get().strip():
            self._entry.delete(0, "end")
            self._entry.insert(0, self.PLACEHOLDER)
            self._entry.configure(fg=self.DIM)
            self._has_placeholder = True

    # ---- positioning & layout -------------------------------------------
    def _dock_top_center(self) -> None:
        sw = self.root.winfo_screenwidth()
        x = max(8, (sw - self.W) // 2)
        self.root.geometry(f"{self.W}x{self._cur_h}+{x}+10")

    def _start_drag(self, event) -> None:
        self._drag = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag(self, event) -> None:
        if not self._drag:
            return
        x = event.x_root - self._drag[0]
        y = event.y_root - self._drag[1]
        self.root.geometry(f"{self.W}x{self._cur_h}+{x}+{y}")

    def _relayout(self) -> None:
        self._ticker.place_forget()
        self._log.place_forget()
        self._confirm.place_forget()

        if self._drawer_open or self._confirm_open:
            h = self.H_DRAWER
            if self._has_ticker:
                self._ticker.place(x=14, y=46, width=self.W - 28, height=18)
                top_y = 68
            else:
                top_y = 52
            if self._confirm_open:
                self._confirm.place(x=14, y=top_y, width=self.W - 28, height=54)
                log_y = top_y + 60
            else:
                log_y = top_y
            log_h = max(48, h - log_y - 12)
            self._log.place(x=14, y=log_y, width=self.W - 28, height=log_h)
        elif self._has_ticker:
            h = self.H_SUB
            self._ticker.place(x=14, y=45, width=self.W - 28, height=18)
        else:
            h = self.H_PILL

        self._cur_h = h
        self._btn_drawer.configure(text="▴" if self._drawer_open else "▾")
        _, accent, border = self.STATE_STYLES.get(self._state, ("ACTIVE", "#38bdf8", "#1e293b"))
        self._shell.coords(self._bg_poly, *_rounded_rect_points(1, 1, self.W - 2, h - 2, 22))
        self._shell.itemconfigure(self._bg_poly, outline=border)
        self._badge.configure(fg=accent)
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self.root.geometry(f"{self.W}x{h}+{x}+{y}")

    def _toggle_drawer(self) -> None:
        self._drawer_open = not self._drawer_open
        self._relayout()

    def _cycle_mode(self) -> None:
        order = ("drive", "guide", "dry-run")
        nxt = order[(order.index(self._mode) + 1) % len(order)]
        self._mode = nxt
        lbl, col = self.MODE_COLORS[nxt]
        self._btn_mode.configure(text=lbl, fg=col)
        if self._on_mode:
            self._on_mode(nxt)

    def _cycle_voice_mode(self) -> None:
        order = ("ptt", "auto", "muted")
        nxt = order[(order.index(self._voice_mode) + 1) % len(order)]
        self._voice_mode = nxt
        lbl, col = self.VOICE_COLORS[nxt]
        self._btn_voice.configure(text=lbl, fg=col)
        if self._on_voice_mode:
            self._on_voice_mode(nxt)

    # ---- animated status orb --------------------------------------------
    def _animate(self) -> None:
        self._phase = (self._phase + 0.28) % (2 * math.pi)
        c = self._orb
        c.delete("all")
        _, accent, _ = self.STATE_STYLES.get(self._state, ("ACTIVE", "#38bdf8", "#1e293b"))

        if self._state == "Listening":
            amp = max(0.2, min(1.0, self._mic_level))
            for i in range(4):
                wave = 0.5 + 0.5 * math.sin(self._phase * 2.0 + i * 1.15)
                bar_h = 3 + 9 * amp * (0.45 + 0.55 * wave)
                x = 5 + i * 5
                c.create_line(x, 14 - bar_h, x, 14 + bar_h, fill=accent, width=3, capstyle="round")
        elif self._state in ("Thinking", "Transcribing"):
            deg = (self._phase * 180 / math.pi) * 2.2
            c.create_oval(5, 5, 23, 23, outline="#1e293b", width=2)
            c.create_arc(5, 5, 23, 23, start=deg, extent=120, style="arc", outline=accent, width=2.5)
        elif self._state in ("On it", "Looking", "Acting", "Waiting for you"):
            r = 5 + 3.2 * (0.5 + 0.5 * math.sin(self._phase * 2.0))
            c.create_oval(14 - r, 14 - r, 14 + r, 14 + r, outline=accent, width=1.8)
            c.create_oval(10, 10, 18, 18, fill=accent, outline="")
        elif self._state == "Stopped":
            c.create_oval(8, 8, 20, 20, fill=accent, outline="")
        else:
            r = 7 + 1.5 * math.sin(self._phase * 0.8)
            c.create_oval(14 - r, 14 - r, 14 + r, 14 + r, outline="#1e3a5f", width=1.5)
            c.create_oval(10, 10, 18, 18, fill=accent, outline="")

        self.root.after(55, self._animate)

    # ---- thread-safe API ------------------------------------------------
    def _post(self, fn) -> None:
        self._q.put(fn)

    def mic_level(self, level: float) -> None:
        self._mic_level = max(0.0, min(1.0, float(level)))

    def status(self, s):
        def f():
            self._state = s
            tag, accent, _ = self.STATE_STYLES.get(s, (s[:7].upper(), "#38bdf8", "#1e293b"))
            self._badge.configure(text=tag, fg=accent)
            if s == "Idle" and not self._drawer_open and not self._confirm_open:
                self._has_ticker = bool(self._ticker_var.get())
            self._relayout()
        self._post(f)

    def heard(self, s):
        def f():
            self._ticker_var.set("› " + s)
            self._ticker.configure(fg=self.FG)
            self._has_ticker = True
            self._relayout()
        self._post(f)

    def log(self, s):
        def f():
            self._log.configure(state="normal")
            self._log.insert("end", s + "\n")
            self._log.see("end")
            self._log.configure(state="disabled")
            if not s.startswith(("kill:", "kill switch:", "voice ready:", "kill hotkey")):
                self._ticker_var.set(s)
                self._ticker.configure(fg=self.DIM)
                self._has_ticker = True
                self._relayout()
        self._post(f)

    def confirm_show(self, p):
        def f():
            self._confirm_lbl.configure(text="Confirm? " + p)
            self._confirm_open = True
            self._relayout()
        self._post(f)

    def confirm_hide(self):
        def f():
            self._confirm_open = False
            self._relayout()
        self._post(f)

    def summon(self) -> None:
        """Bring the floating pill to top-center and focus its command input (thread-safe)."""
        def f():
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self._dock_top_center()
            self.root.lift()
            self.root.focus_force()
            self._entry.focus_set()
        self._post(f)

    def hide(self) -> None:
        """Hide the floating pill to the tray (thread-safe)."""
        self._post(self.root.withdraw)

    def set_mode_display(self, mode: str) -> None:
        def f():
            if mode in self.MODE_COLORS:
                self._mode = mode
                lbl, col = self.MODE_COLORS[mode]
                self._btn_mode.configure(text=lbl, fg=col)
        self._post(f)

    def set_voice_display(self, vmode: str) -> None:
        def f():
            if vmode in self.VOICE_COLORS:
                self._voice_mode = vmode
                lbl, col = self.VOICE_COLORS[vmode]
                self._btn_voice.configure(text=lbl, fg=col)
        self._post(f)

    def quit(self) -> None:
        self._post(self._close)

    # ---- internals ------------------------------------------------------
    def _submit(self):
        if self._has_placeholder:
            return
        text = self._entry.get().strip()
        self._entry.delete(0, "end")
        if text:
            focus_target_window()
            self._on_submit(text)

    def _yes_click(self):
        focus_target_window()
        self._on_yes()

    def _no_click(self):
        focus_target_window()
        self._on_no()

    def _stop_click(self):
        self.overlay.clear()
        self._on_stop()

    def _pump(self):
        try:
            while True:
                self._q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(40, self._pump)

    def _close(self):
        self.overlay.clear()
        self._on_stop()
        self.root.destroy()

    def mainloop(self):
        self.root.mainloop()
