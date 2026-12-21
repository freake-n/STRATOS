"""Configuration: built-in defaults, overridden by config.yaml, overridden by env vars."""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any

import yaml


def app_dir() -> Path:
    """Return the application directory (next to STRATOS.exe when frozen, else repo root)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(rel: str) -> Path:
    """Resolve a bundled resource whether running from source or a PyInstaller bundle."""
    base = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "_MEIPASS", None) else app_dir()
    cand = base / rel
    return cand if cand.exists() else app_dir() / rel


def find_config_path(path: str | None = None) -> Path:
    if path:
        return Path(path)
    for cand in (
        Path("config.yaml"),
        app_dir() / "config.yaml",
        Path.home() / ".stratos" / "config.yaml",
        resource_path("config.yaml"),
    ):
        if cand.exists():
            return cand
    return app_dir() / "config.yaml"


class Cfg(dict):
    """dict with attribute access (cfg.llm.base_url)."""

    def __getattr__(self, k: str) -> Any:
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e


def _wrap(o: Any) -> Any:
    if isinstance(o, dict):
        return Cfg({k: _wrap(v) for k, v in o.items()})
    return o


DEFAULTS: dict = {
    "llm": {
        "base_url": "http://127.0.0.1:8081/v1",
        "api_key": "not-needed",
        "model": "gemini-3.7-flash",
        "vision": True,          # send screenshots; set false for text-only models
        "stream": True,          # stream tokens so actions run as they arrive
        "temperature": 0.1,
        "max_tokens": 900,
        "timeout": 60,
    },
    "stt": {
        "model": "base.en",       # faster-whisper model: tiny.en, base.en, small.en, ...
        "device": "cpu",
        "compute_type": "int8",
        "language": "en",
        "mode": "push_to_talk",   # push_to_talk | always_on
        "ptt_key": "f9",
        "wake_word": "",          # e.g. "stratos" (always_on only); empty = none
        "silence_ms": 600,
        "energy_threshold": 0.012,
        "vad_margin_db": 12.0,    # dB above adaptive room noise floor for always_on VAD
        "noise_escape_ms": 750,   # close utterance if steady fan/hum persists after speech
        "beam_size": 2,
        "initial_prompt": "Stratos, Jarvis, Chrome, Notepad, Calculator, VS Code, scroll down, click, open, type, press.",
        "input_device": None,
    },
    "tts": {"enabled": True, "rate": 190, "ack": True},
    "screen": {
        "monitor": 1,
        "max_side": 1280,
        "jpeg_quality": 70,
        "settle_timeout": 2.0,
    },
    "agent": {
        "max_steps": 25,
        "mouse_speed": 0.12,
        "mode": "drive",          # drive | guide | dry-run
        "use_uia": True,          # Windows UI Automation element list (more accurate clicks)
        "uia_max_elements": 70,
        "uia_budget_s": 0.9,
        "session_memory": 5,
        "mouse_takeover": True,   # Skydive-style: yield immediately if you move the mouse
        "visual_overlay": True,   # Skydive-style: click pulses & on-screen callout highlights
        "instant_commands": True, # ~1ms local grammar (scroll, tabs, zoom, open, click, type)
        "telemetry": True,        # log six-clock timings to ~/.stratos/runs/*.jsonl
    },
    "safety": {
        "confirm_risky": True,
        "confirm_timeout": 30,
        "allow_shell": False,
        "kill_hotkey": "<ctrl>+<alt>+q",
        "summon_hotkey": "<ctrl>+<alt>+<space>",
        "double_esc_abort": True,
        "blocked_apps": [],
        "blocked_window_patterns": [
            "1password", "bitwarden", "keepass", "lastpass", "password manager",
        ],
        "confirm_keywords": [
            "send", "delete", "remove", "pay", "purchase", "buy", "order", "submit",
            "transfer", "format", "uninstall", "install", "sign out", "log out",
            "post", "publish", "empty", "overwrite", "reset",
        ],
    },
}


def _merge(base: dict, over: dict) -> None:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v


def load_config(path: str | None = None) -> Cfg:
    data = copy.deepcopy(DEFAULTS)
    p = find_config_path(path)
    if p.exists():
        _merge(data, yaml.safe_load(p.read_text(encoding="utf-8")) or {})
    env = os.environ
    if env.get("STRATOS_BASE_URL"):
        data["llm"]["base_url"] = env["STRATOS_BASE_URL"]
    if env.get("STRATOS_API_KEY"):
        data["llm"]["api_key"] = env["STRATOS_API_KEY"]
    if env.get("STRATOS_MODEL"):
        data["llm"]["model"] = env["STRATOS_MODEL"]
    return _wrap(data)
