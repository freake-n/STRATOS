"""Teachable Voice & Text Macros (~/.stratos/macros.json) for instant multi-step workflows."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .instant import match_instant

DEFAULT_PATH = Path.home() / ".stratos" / "macros.json"

_TEACH_RE = re.compile(
    r"^(?:teach|save|create|add)\s+(?:a\s+)?macro\s+([a-z0-9 _\-]{2,40}?)\s*(?::|as|->|=)\s*(.+)$",
    re.I,
)
_DEL_RE = re.compile(r"^(?:delete|remove|forget)\s+(?:the\s+)?macro\s+([a-z0-9 _\-]{2,40})$", re.I)
_LIST_RE = re.compile(r"^(?:list\s+)?macros$|^show\s+macros$", re.I)
_SPLIT_STEPS = re.compile(r"\s*(?:,|;|\bthen\b|\band\s+then\b)\s*", re.I)


def _norm_name(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 _\-]", "", name.lower()).split())


class MacroStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path else DEFAULT_PATH

    def all(self) -> dict[str, list[str]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError):
            return {}
        macros = raw.get("macros") if isinstance(raw, dict) else None
        if not isinstance(macros, dict):
            return {}
        out: dict[str, list[str]] = {}
        for k, v in macros.items():
            nk = _norm_name(str(k))
            if nk and isinstance(v, list):
                steps = [str(s).strip() for s in v if str(s).strip()]
                if steps:
                    out[nk] = steps[:20]
        return out

    def _save(self, macros: dict[str, list[str]]) -> None:
        if not macros:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps({"version": 1, "macros": macros}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            raise ValueError(f"could not save macros: {exc}") from exc

    def teach(self, name: str, steps: list[str]) -> tuple[str, list[str]]:
        nk = _norm_name(name)
        clean = [s.strip() for s in steps if s and s.strip()]
        if not nk or not clean:
            raise ValueError("macro name and steps must be non-empty")
        macros = self.all()
        macros[nk] = clean[:20]
        self._save(macros)
        return nk, macros[nk]

    def delete(self, name: str) -> str | None:
        nk = _norm_name(name)
        macros = self.all()
        if nk not in macros:
            return None
        del macros[nk]
        self._save(macros)
        return nk

    def resolve(self, phrase: str) -> tuple[str, list[str]] | None:
        """Match 'morning routine' or 'run morning routine' against saved macros."""
        s = _norm_name(phrase)
        s = re.sub(r"^(?:run|start|trigger|execute)\s+(?:macro\s+)?", "", s).strip()
        macros = self.all()
        if s in macros:
            return s, macros[s]
        return None

    def handle_command(self, text: str) -> tuple[str, str] | None:
        """Handle macro management phrases locally. Returns (status_msg, spoken_msg) or None."""
        t = (text or "").strip()
        if _LIST_RE.match(t):
            macros = self.all()
            if not macros:
                return "No macros saved. Say: 'teach macro morning: open chrome, open downloads'", "No macros saved yet."
            lines = [f"{k} -> {', '.join(v)}" for k, v in macros.items()]
            return "Macros:\n" + "\n".join(lines), f"You have {len(macros)} saved macros."

        if m := _TEACH_RE.match(t):
            name, body = m.group(1), m.group(2)
            steps = [s for s in _SPLIT_STEPS.split(body) if s.strip()]
            nk, saved = self.teach(name, steps)
            return f"Saved macro '{nk}' ({len(saved)} steps).", f"Saved macro {nk}."

        if m := _DEL_RE.match(t):
            removed = self.delete(m.group(1))
            if removed:
                return f"Deleted macro '{removed}'.", f"Deleted macro {removed}."
            return f"No macro named '{m.group(1).strip()}'.", "Macro not found."

        return None

    @staticmethod
    def compile_steps(steps: list[str], window: str = "") -> list[dict] | None:
        """Compile macro step phrases into instant actions if every step is instant-compatible."""
        acts: list[dict] = []
        for step in steps:
            low = step.strip().lower()
            if m := re.fullmatch(r"wait\s+(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)?", low):
                acts.append({"a": "wait", "s": min(10.0, float(m.group(1)))})
                continue
            if m := re.fullmatch(r"say\s+(.+)", step.strip(), re.I):
                acts.append({"a": "say", "text": m.group(1).strip(" \"'")})
                continue
            matched = match_instant(step, window=window)
            if not matched:
                return None
            acts.extend(matched)
        return acts
