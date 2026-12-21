"""Per-app user notes (~/.stratos/app-notes.json), injected only when that app is active."""
from __future__ import annotations

import json
from pathlib import Path

from .redact import redact

DEFAULT_PATH = Path.home() / ".stratos" / "app-notes.json"
MAX_APPS = 15
MAX_NOTES_PER_APP = 6
MAX_NOTE_CHARS = 200


def app_key(name: str) -> str:
    key = (name or "").strip().lower()
    for suffix in (".exe", ".app"):
        key = key.removesuffix(suffix)
    return key.strip()


class AppNotes:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path else DEFAULT_PATH

    def all(self) -> dict[str, list[str]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError):
            return {}
        apps = raw.get("apps") if isinstance(raw, dict) else None
        if not isinstance(apps, dict):
            return {}
        out: dict[str, list[str]] = {}
        for name, lines in apps.items():
            if not isinstance(name, str) or not isinstance(lines, list) or len(out) >= MAX_APPS:
                continue
            clean = [
                redact(str(x).strip())[:MAX_NOTE_CHARS]
                for x in lines
                if isinstance(x, str) and x.strip()
            ]
            if clean:
                out[name.strip()] = clean[:MAX_NOTES_PER_APP]
        return out

    def _save(self, notes: dict[str, list[str]]) -> None:
        if not notes:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"version": 1, "apps": notes}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def for_window(self, window_title: str | None) -> tuple[str, list[str]] | None:
        """Match notes whose app name matches or appears as a whole phrase in the active window title."""
        wt = app_key(window_title or "")
        if not wt:
            return None
        for app, lines in self.all().items():
            k = app_key(app)
            if not k:
                continue
            if wt == k or k in wt:
                return app, lines
        return None

    def add(self, app: str, note: str) -> tuple[str, list[str]]:
        app = app.strip()
        note = redact(note.strip())
        if not app or not note:
            raise ValueError("app and note must be non-empty")
        if len(note) > MAX_NOTE_CHARS:
            raise ValueError(f"note must be <= {MAX_NOTE_CHARS} characters")
        notes = self.all()
        stored = next((a for a in notes if app_key(a) == app_key(app)), None)
        if stored is None:
            if len(notes) >= MAX_APPS:
                raise ValueError(f"at most {MAX_APPS} apps supported")
            stored, notes[app] = app, []
        if note in notes[stored]:
            raise ValueError(f"{stored} already has that note")
        if len(notes[stored]) >= MAX_NOTES_PER_APP:
            raise ValueError(f"{stored} already has {MAX_NOTES_PER_APP} notes")
        notes[stored].append(note)
        self._save(notes)
        return stored, notes[stored]

    def remove(self, app: str) -> str | None:
        notes = self.all()
        stored = next((a for a in notes if app_key(a) == app_key(app)), None)
        if stored is None:
            return None
        del notes[stored]
        self._save(notes)
        return stored

    def clear(self) -> None:
        self._save({})
