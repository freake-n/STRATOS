"""Scrub API keys, bearer tokens, and secrets from logs, UI output, and telemetry."""
from __future__ import annotations

import os
import re

MARK = "[redacted]"
_SECRET_SUFFIXES = ("_API_KEY", "_KEY", "_TOKEN", "_SECRET")
_KNOWN_ENVS = (
    "STRATOS_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]{6,}", re.I), r"\1 " + MARK),
    (re.compile(r"([?&;](?:key|api[_-]?key|apikey|access[_-]?token|token|secret|sig|signature)=)[^&\s\"'<>]+", re.I), r"\1" + MARK),
    (re.compile(r"((?:x-goog-api-key|x-api-key|api[_-]?key|access[_-]?token|authorization)\"?\s*[:=]\s*\"?)(?!Bearer\b|Basic\b)[^\s\"',;&}]{6,}", re.I), r"\1" + MARK),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), MARK),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"), MARK),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{8,}"), MARK),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"), MARK),
]


def _env_secrets() -> list[str]:
    names = set(_KNOWN_ENVS) | {k for k in os.environ if k.upper().endswith(_SECRET_SUFFIXES)}
    vals = {os.environ.get(n, "") for n in names}
    return sorted((v for v in vals if len(v) >= 8), key=len, reverse=True)


def redact(text: str) -> str:
    """Return `text` with known secret env values and common token shapes replaced."""
    if not text:
        return text
    out = str(text)[:65536]
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    for sec in _env_secrets():
        out = out.replace(sec, MARK)
    return out
