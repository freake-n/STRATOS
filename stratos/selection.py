"""Selection & Clipboard Lens: read highlighted or copied text safely without clobbering the clipboard."""
from __future__ import annotations

import re
import sys
import time

_READ_ALOUD_RE = re.compile(
    r"^(?:read\s+(?:this|that|selection|clipboard)(?:\s+aloud)?|speak\s+(?:this|selection|clipboard))$",
    re.I,
)
_SELECTION_TASK_RE = re.compile(
    r"\b(?:what\s+i\s+(?:selected|highlighted|copied)|selected\s+text|on\s+my\s+clipboard|"
    r"fix\s+grammar\s+on\s+this|rewrite\s+this|summarize\s+this|explain\s+this|translate\s+this)\b",
    re.I,
)


def is_read_aloud(text: str) -> bool:
    return bool(_READ_ALOUD_RE.match((text or "").strip()))


def needs_selection_context(text: str) -> bool:
    return bool(_SELECTION_TASK_RE.search(text or ""))


def grab_selection(prefer_clipboard_only: bool = False) -> str:
    """Copy the current selection (preserving prior clipboard if nothing new was copied) and return text."""
    try:
        import pyperclip
    except Exception:
        return ""

    old = ""
    try:
        old = pyperclip.paste() or ""
    except Exception:
        old = ""

    if prefer_clipboard_only:
        return old.strip()[:4000]

    sentinel = f"__STRATOS_SEL_{time.monotonic_ns()}__"
    try:
        import pyautogui
        from .uia import focus_target_window

        focus_target_window()
        pyperclip.copy(sentinel)
        pyautogui.hotkey("command" if sys.platform == "darwin" else "ctrl", "c")
        time.sleep(0.12)
        got = pyperclip.paste() or ""
        if got and got != sentinel:
            # Restore user's original clipboard after grabbing selection
            try:
                pyperclip.copy(old)
            except Exception:
                pass
            return got.strip()[:4000]
        # Nothing was selected; restore original clipboard and return it as fallback
        try:
            pyperclip.copy(old)
        except Exception:
            pass
    except Exception:
        try:
            pyperclip.copy(old)
        except Exception:
            pass
    return old.strip()[:4000]
