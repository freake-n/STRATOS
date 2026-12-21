"""Windows system tray integration for STRATOS (pystray, best-effort)."""
from __future__ import annotations

import os
import subprocess
import sys
import threading

from .config import find_config_path, resource_path


def _load_tray_image():
    from PIL import Image, ImageDraw

    png = resource_path("assets/stratos.png")
    if png.exists():
        return Image.open(png).convert("RGBA")
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(11, 16, 27, 255), outline=(56, 189, 248, 255), width=3)
    d.ellipse((18, 18, 46, 46), fill=(52, 211, 153, 255))
    return img


class TrayIcon:
    """Runs a pystray notification-area icon on a daemon thread."""

    def __init__(self, on_summon, on_hide, on_stop, on_mode, on_voice_mode, on_exit):
        self._on_summon = on_summon
        self._on_hide = on_hide
        self._on_stop = on_stop
        self._on_mode = on_mode
        self._on_voice_mode = on_voice_mode
        self._on_exit = on_exit
        self._icon = None

    def start(self) -> bool:
        try:
            import pystray
            from pystray import Menu, MenuItem
        except Exception:
            return False

        def open_cfg():
            p = find_config_path(None)
            if p.exists():
                if sys.platform == "win32":
                    os.startfile(str(p))  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(p)])

        menu = Menu(
            MenuItem("Summon Pill (Ctrl+Alt+Space)", lambda _i, _m: self._on_summon(), default=True),
            MenuItem("Hide Pill to Tray", lambda _i, _m: self._on_hide()),
            Menu.SEPARATOR,
            MenuItem(
                "Mode",
                Menu(
                    MenuItem("Drive (Act)", lambda _i, _m: self._on_mode("drive")),
                    MenuItem("Guide (Draw & Explain)", lambda _i, _m: self._on_mode("guide")),
                    MenuItem("Dry-run (Preview)", lambda _i, _m: self._on_mode("dry-run")),
                ),
            ),
            MenuItem(
                "Voice",
                Menu(
                    MenuItem("Push-to-Talk (F9)", lambda _i, _m: self._on_voice_mode("ptt")),
                    MenuItem("Always-on (VAD)", lambda _i, _m: self._on_voice_mode("auto")),
                    MenuItem("Muted", lambda _i, _m: self._on_voice_mode("muted")),
                ),
            ),
            Menu.SEPARATOR,
            MenuItem("Stop Current Task", lambda _i, _m: self._on_stop()),
            MenuItem("Open config.yaml", lambda _i, _m: open_cfg()),
            Menu.SEPARATOR,
            MenuItem("Exit STRATOS", lambda _i, _m: self._on_exit()),
        )
        self._icon = pystray.Icon("STRATOS", _load_tray_image(), "STRATOS — Desktop AI Agent", menu)
        threading.Thread(target=self._icon.run, daemon=True).start()
        return True

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
