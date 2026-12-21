"""Safety policy. Every real action is assessed before it runs: allow, confirm, or block."""
from __future__ import annotations

import re
from dataclasses import dataclass

CONTROL = {
    "observe", "done", "say", "ask", "wait", "move", "scroll", "read_selection",
    "highlight", "annotate", "circle", "arrow", "step", "card", "answer", "erase", "clear_annotations",
}
GUIDE_ALLOWED = CONTROL

DANGEROUS_SHELL = [
    r"\brm\s+-[a-z]*r[a-z]*f", r"\brm\s+-[a-z]*f[a-z]*r", r"\bdel\s+/[sfq]", r"\brmdir\s+/s",
    r"\bformat\s+[a-z]:", r"\bshutdown\b", r"\bmkfs\b", r"\bdd\s+if=", r"\breg\s+delete",
    r"\bcipher\s+/w", r":\(\)\s*\{", r"\bdiskpart\b", r"remove-item\b.*-recurse",
    r"curl[^|]*\|\s*(sh|bash|python|pwsh|powershell)",
    r"wget[^|]*\|\s*(sh|bash|python|pwsh|powershell)",
    r"(iwr|invoke-webrequest)[^|]*\|\s*iex",
]

BLOCKED_KEYS = {"ctrl+alt+delete", "ctrl+alt+del"}
CONFIRM_KEYS = {"alt+f4", "ctrl+w", "ctrl+q", "ctrl+shift+w", "cmd+q", "cmd+w"}
CREDENTIAL_PAT = re.compile(r"\b(password|passcode|passphrase|pin|otp|2fa|cvv|card number|secret)\b", re.I)
_MD_LINK_RE = re.compile(r"^\[[^\]]*\]\(([^)\s]+)\)$")


def clean_url(raw: str) -> str:
    """Strip Markdown [label](url) or <url> wrappers that LLMs sometimes emit."""
    u = str(raw or "").strip()
    m = _MD_LINK_RE.match(u)
    if m:
        u = m.group(1).strip()
    if u.startswith("<") and u.endswith(">"):
        u = u[1:-1].strip()
    return u


@dataclass
class Verdict:
    level: str          # "allow" | "confirm" | "block"
    reason: str = ""


ALLOW = Verdict("allow")


class SafetyPolicy:
    def __init__(self, cfg):
        s = cfg.safety
        self.confirm_risky = bool(s.confirm_risky)
        self.allow_shell = bool(s.allow_shell)
        self.mode = str(getattr(cfg.agent, "mode", "drive")).lower()
        self.blocked_apps = [a.lower() for a in s.blocked_apps]
        self.blocked_windows = [w.lower() for w in s.blocked_window_patterns]
        kws = [re.escape(k) for k in s.confirm_keywords]
        self.kw = re.compile(r"\b(" + "|".join(kws) + r")\b", re.I) if kws else None
        self._dangerous = [re.compile(p, re.I) for p in DANGEROUS_SHELL]

    def assess(self, act: dict, goal: str = "", window: str = "", element: str = "",
               is_password: bool = False, mode: str | None = None) -> Verdict:
        name = str(act.get("a", "")).lower()
        active_mode = (mode or self.mode).lower()
        if active_mode == "guide" and name not in GUIDE_ALLOWED:
            return Verdict("block", "Guide mode only points and explains — switch to Drive to act")

        if name in CONTROL:
            return ALLOW

        wl = (window or "").lower()
        for pat in self.blocked_windows:
            if pat in wl:
                return Verdict("block", f"active window looks protected ('{pat}')")

        if is_password or (name == "type" and CREDENTIAL_PAT.search(element or "")):
            return Verdict("block", "refusing to interact with a password/credential field")

        if name == "shell":
            if not self.allow_shell:
                return Verdict("block", "shell access is disabled in config")
            cmd = str(act.get("cmd", ""))
            if any(p.search(cmd) for p in self._dangerous):
                return Verdict("block", "command matches a destructive pattern")
            return Verdict("confirm", f"run shell command: {cmd[:80]}")

        if name == "open":
            app = str(act.get("app", "")).lower()
            if any(b in app for b in self.blocked_apps):
                return Verdict("block", f"app '{app}' is on the blocked list")

        if name == "url":
            u = clean_url(act.get("url", ""))
            if not re.match(r"^(https?://|mailto:[^@\s]+@[^@\s]+)", u, re.I):
                return Verdict("block", "only http(s) and mailto URLs are allowed")

        if name == "key":
            raw = act.get("keys") or act.get("key") or ""
            parts = raw if isinstance(raw, list) else str(raw).split("+")
            combo = "+".join(str(p).strip().lower() for p in parts)
            if combo in BLOCKED_KEYS:
                return Verdict("block", "that key combination is blocked")
            if combo in CONFIRM_KEYS:
                return Verdict("confirm", "closes or quits the active window/app")

        if act.get("risk") is True:
            return Verdict("confirm", str(act.get("why") or "flagged as consequential"))

        if self.confirm_risky and self.kw:
            hay = f"{act.get('why', '')} {element}"
            m = self.kw.search(hay)
            if m:
                return Verdict("confirm", f"involves '{m.group(1)}'")

        return ALLOW
