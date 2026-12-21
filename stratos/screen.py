"""Screen capture: grab, wait for the screen to settle, mark the cursor, map coordinates.

Model coordinates use a normalised 0-1000 grid so they are independent of resolution/DPI.
"""
from __future__ import annotations

import io
import time
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw

THUMB = (64, 36)


@dataclass
class Frame:
    jpeg: bytes
    width: int
    height: int
    thumb: np.ndarray
    ts: float = field(default_factory=time.time)


def thumb_diff(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None:
        return 99.0
    return float(np.abs(a - b).mean())


class Screen:
    def __init__(self, cfg):
        self.cfg = cfg
        self.mon = {"left": 0, "top": 0, "width": 1, "height": 1}

    # ---- capture -------------------------------------------------------
    def _capture(self) -> Image.Image:
        import mss

        with mss.mss() as sct:
            idx = min(max(int(self.cfg.screen.monitor), 1), len(sct.monitors) - 1)
            mon = sct.monitors[idx]
            raw = sct.grab(mon)
        self.mon = dict(mon)
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    @staticmethod
    def _thumb(img: Image.Image) -> np.ndarray:
        return np.asarray(img.convert("L").resize(THUMB), dtype=np.float32)

    def _cursor_norm(self):
        try:
            import pyautogui

            x, y = pyautogui.position()
        except Exception:
            return None
        return self.from_screen(x, y)

    def _encode(self, img: Image.Image) -> Frame:
        side = int(self.cfg.screen.max_side)
        w, h = img.size
        s = min(1.0, side / max(w, h))
        small = img.resize((max(1, int(w * s)), max(1, int(h * s))), Image.LANCZOS) if s < 1 else img.copy()
        cur = self._cursor_norm()
        if cur:
            d = ImageDraw.Draw(small)
            cx, cy, r = cur[0] / 1000 * small.width, cur[1] / 1000 * small.height, 10
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 0, 0), width=3)
        buf = io.BytesIO()
        small.save(buf, "JPEG", quality=int(self.cfg.screen.jpeg_quality))
        return Frame(buf.getvalue(), small.width, small.height, self._thumb(img))

    def snapshot(self) -> Frame:
        return self._encode(self._capture())

    def settled(self, timeout: float | None = None, interval: float = 0.12,
                threshold: float = 0.8, min_wait: float = 0.08) -> Frame:
        """Poll until two consecutive frames match (animations/loading done), then encode once."""
        timeout = float(self.cfg.screen.settle_timeout) if timeout is None else timeout
        time.sleep(min_wait)
        deadline = time.time() + timeout
        img = self._capture()
        prev = self._thumb(img)
        stable = 0
        while time.time() < deadline:
            time.sleep(interval)
            img = self._capture()
            cur = self._thumb(img)
            if thumb_diff(prev, cur) < threshold:
                stable += 1
                if stable >= 2:
                    break
            else:
                stable = 0
            prev = cur
        return self._encode(img)

    # ---- coordinates ---------------------------------------------------
    def to_screen(self, nx: float, ny: float) -> tuple[int, int]:
        m = self.mon
        return int(m["left"] + nx / 1000 * m["width"]), int(m["top"] + ny / 1000 * m["height"])

    def from_screen(self, px: float, py: float):
        m = self.mon
        nx = (px - m["left"]) / m["width"] * 1000
        ny = (py - m["top"]) / m["height"] * 1000
        if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
            return None
        return nx, ny
