"""Instant commands: ~1ms local grammar matched before any LLM call.

Examples:
    scroll down | scroll up 5 | page down | scroll down half a page
    again | a little more | another page          (within 15s of a scroll)
    next tab | previous tab | zoom in | zoom out | undo
    find | go back | go forward | reload | new tab  (when a browser is active)
    click | double click | right click
    press ctrl+t | press enter | press volumeup
    type hello | type "see you at 5"
    open chrome | open downloads | open github.com | open mailto:hi@example.com
"""
from __future__ import annotations

import re
import time

REPEAT_WINDOW_S = 15.0
DEFAULT_NOTCHES = 4
MAX_NOTCHES = 30

_POLITE = re.compile(r"^(?:please\s+|hey\s+(?:stratos|jarvis)[,\s]+|(?:stratos|jarvis)[,\s]+|can you\s+|could you\s+)+", re.I)
_PLEASE_END = re.compile(r"[\s,]+please[.!]*$", re.I)
_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)

_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,2})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)(?:page|screen)s?$",
    re.I,
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_REPEAT = re.compile(
    r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$",
    re.I,
)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$", re.I)
_PRESS = re.compile(r"^press\s+([a-z0-9_+ \-]+)$", re.I)
_SNAP = re.compile(
    r"^(?:snap\s+(left|right)|(?:(maximize|minimize)(?:\s+(?:this\s+)?window)?)|"
    r"(show\s+desktop)|switch\s+window|(next|previous|prev)\s+desktop)$",
    re.I,
)
_SPLIT = re.compile(r"^(?:put\s+|tile\s+|open\s+)?side\s+by\s+side\s+([\w .+\-]{1,30}?)\s+and\s+([\w .+\-]{1,30})$", re.I)
_READ_ALOUD = re.compile(
    r"^(?:read\s+(?:this|that|selection|clipboard)(?:\s+aloud)?|speak\s+(?:this|selection|clipboard))$",
    re.I,
)

_SHORTCUT_PHRASES = {
    "find": r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?",
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page",
    "forward": r"go\s+forward",
    "reload": r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?",
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab",
    "undo": r"undo(?:\s+(?:that|it|this))?",
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _SHORTCUT_PHRASES.items()) + ")$", re.I)
_BROWSER_ONLY = {"find", "back", "forward", "reload", "new_tab"}
_BROWSER_HINT = re.compile(r"\b(?:chrome|edge|msedge|brave|firefox|opera|vivaldi|arc|zen|browser|chromium)\b", re.I)

_COMMON_TLDS = {
    "com", "org", "net", "io", "ai", "dev", "app", "co", "edu", "gov", "me", "tv", "gg", "uk", "de", "fr", "in",
    "jp", "ca", "au", "info", "biz", "xyz", "tech", "cloud", "sh", "to", "ly", "fm", "so",
}
_DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,24})(?::\d{1,5})?(?:[/?#].*)?$", re.I)
_OPEN_NAME = re.compile(r"^[\w .+\-():/]+$")
_NUM_WORDS = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def is_browser(window_title: str | None) -> bool:
    return bool(window_title and _BROWSER_HINT.search(window_title))


def _quoted(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    if len(s) >= 2 and s[0] == "“" and s[-1] == "”":
        return s[1:-1]
    return None


def _resolve_link(raw: str) -> str | None:
    s = raw.strip()
    if re.match(r"^https?://", s, re.I):
        return s
    if re.match(r"^mailto:[^@\s]+@[^@\s]+", s, re.I):
        return s
    cand = s[:-1] if s.endswith(".") and not any(c in s for c in "/#?") else s
    m = _DOMAIN.match(cand)
    if m and m.group(1).lower() in _COMMON_TLDS and not cand.lower().endswith((".exe", ".app", ".txt", ".md", ".pdf")):
        return "https://" + cand
    return None


def match_instant(
    text: str,
    *,
    window: str = "",
    cursor_norm: tuple[float, float] | None = None,
    last_scroll: tuple[float, int] | None = None,
    now: float | None = None,
) -> list[dict] | None:
    """Return a list of action dicts to run immediately, or None to send to the LLM."""
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > 300:
        return None
    now = time.monotonic() if now is None else now
    req = _POLITE.sub("", text.strip())
    req = _PLEASE_END.sub("", req).strip()
    if not req:
        return None

    # Open URL / mailto / app / folder before stripping trailing dots (domain names!)
    m_open = re.fullmatch(r"open\s+(.+)", req, re.I)
    if m_open:
        rest = m_open.group(1).strip()
        q = _quoted(rest)
        target = q if q is not None else rest
        link = _resolve_link(target)
        if link:
            return [{"a": "url", "url": link}]

    s = req.replace("’", "'").rstrip(" .!").strip()
    if not s:
        return None
    low = s.lower()

    # Instant shortcuts (browser-scoped when needed)
    if not any(q in s for q in "\"'“”"):
        ms = _SHORTCUT.match(low)
        if ms and ms.lastgroup:
            g = ms.lastgroup
            if g in _BROWSER_ONLY and not is_browser(window):
                return None
            keys = {
                "find": "ctrl+f",
                "back": "alt+left",
                "forward": "alt+right",
                "reload": "ctrl+r",
                "new_tab": "ctrl+t",
                "undo": "ctrl+z",
            }[g]
            return [{"a": "key", "keys": keys}]

    # Read selected / copied text aloud locally
    if _READ_ALOUD.match(low):
        return [{"a": "read_selection", "clipboard_only": "clipboard" in low}]

    # Window snap & workspace choreography
    if msnap := _SNAP.match(low):
        if msnap.group(1):
            return [{"a": "key", "keys": f"win+{msnap.group(1).lower()}"}]
        if msnap.group(2):
            return [{"a": "key", "keys": "win+up" if msnap.group(2).lower() == "maximize" else "win+down"}]
        if msnap.group(3):
            return [{"a": "key", "keys": "win+d"}]
        if "switch" in low:
            return [{"a": "key", "keys": "alt+tab"}]
        if msnap.group(4):
            d = "right" if msnap.group(4).lower() == "next" else "left"
            return [{"a": "key", "keys": f"win+ctrl+{d}"}]

    if msplit := _SPLIT.match(low):
        a1, a2 = msplit.group(1).strip(), msplit.group(2).strip()
        return [
            {"a": "open", "app": a1},
            {"a": "wait", "s": 0.9},
            {"a": "key", "keys": "win+left"},
            {"a": "open", "app": a2},
            {"a": "wait", "s": 0.9},
            {"a": "key", "keys": "win+right"},
        ]

    # Tab switching / Zoom
    mt = _TAB.match(low)
    if mt:
        return [{"a": "key", "keys": "ctrl+tab" if mt.group(1) == "next" else "ctrl+shift+tab"}]
    mz = _ZOOM.match(low)
    if mz:
        return [{"a": "key", "keys": "ctrl+=" if mz.group(1) == "in" else "ctrl+-"}]

    # Literal typing (short & non-tasky, or quoted)
    if low.startswith("type ") and len(s) > 5:
        body_raw = s[5:].strip()
        q = _quoted(body_raw)
        body = q if q is not None else body_raw
        if q is None and (_ARTICLE.match(body) or _TASKY.search(body)):
            return None
        if body and body.isprintable():
            return [{"a": "type", "text": body, "enter": False}]

    # Open app or folder
    if low.startswith("open ") and len(s) > 5:
        name = re.sub(r"^(?:the|my)\s+", "", s[5:].strip(), flags=re.I).strip()
        name = re.sub(r"\s+(?:app|application|folder)$", "", name, flags=re.I).strip()
        if (
            name
            and len(name) <= 60
            and len(name.split()) <= 4
            and _OPEN_NAME.match(name)
            and not _ARTICLE.match(name)
            and not _TASKY.search(name)
            and name.lower() not in {"tab", "window", "it", "this", "that", "up", "new tab"}
        ):
            return [{"a": "open", "app": name}]
        return None

    # Click at current cursor
    mc = _CLICK.match(low)
    if mc:
        cx, cy = cursor_norm if cursor_norm else (500, 500)
        kind = (mc.group(1) or "").lower()
        if kind == "double":
            return [{"a": "double_click", "x": round(cx), "y": round(cy)}]
        if kind == "right":
            return [{"a": "right_click", "x": round(cx), "y": round(cy)}]
        return [{"a": "click", "x": round(cx), "y": round(cy)}]

    # Press key chord
    mp = _PRESS.match(low)
    if mp:
        chord = "+".join(p.strip() for p in re.split(r"[\s+]+", mp.group(1).strip()) if p.strip())
        if chord:
            return [{"a": "key", "keys": chord}]

    # Scroll & Repeat
    ms = _SCROLL.match(low)
    if ms:
        sign = 1 if ms.group(1).lower() == "down" else -1
        amt = DEFAULT_NOTCHES
        if ms.group(2):
            amt = max(1, min(MAX_NOTCHES, int(ms.group(2))))
        elif ms.group(3):
            phrase = ms.group(3).lower()
            amt = 2 if "bit" in phrase or "little" in phrase else (8 if "lot" in phrase else 4)
        return [{"a": "scroll", "dy": sign * amt}]

    mpage = _PAGE_SCROLL.match(low) or _PAGE_KEY.match(low)
    if mpage:
        if mpage.re is _PAGE_KEY:
            sign = 1 if mpage.group(1).lower() == "down" else -1
            return [{"a": "scroll", "dy": sign * 10}]
        sign = 1 if mpage.group(1).lower() == "down" else -1
        if mpage.group(2):
            return [{"a": "scroll", "dy": sign * 5}]
        pages = _NUM_WORDS.get((mpage.group(3) or "1").lower())
        if pages is None:
            pages = max(1, min(5, int(mpage.group(3))))
        return [{"a": "scroll", "dy": sign * 10 * pages}]

    if last_scroll and (now - last_scroll[0]) <= REPEAT_WINDOW_S:
        mr = _REPEAT.match(low)
        if mr:
            dy = last_scroll[1]
            if mr.group(2):
                dy = (1 if dy > 0 else -1) * max(1, abs(dy) // 2)
            return [{"a": "scroll", "dy": dy}]
        if _ANOTHER_PAGE.match(low):
            return [{"a": "scroll", "dy": last_scroll[1]}]
    elif _ANOTHER_PAGE.match(low):
        return [{"a": "scroll", "dy": 10}]

    return None
