"""Local timing & step telemetry (~/.stratos/runs/*.jsonl) with `replay` formatting."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .redact import redact

DEFAULT_RUNS_DIR = Path.home() / ".stratos" / "runs"


class RunLogger:
    def __init__(self, runs_dir: str | Path | None = None, enabled: bool = True):
        self.dir = Path(runs_dir).expanduser() if runs_dir else DEFAULT_RUNS_DIR
        self.enabled = enabled
        self.path: Path | None = None

    def start(self, goal: str, mode: str, model: str) -> None:
        if not self.enabled:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.path = None
            return
        ts = time.strftime("%Y%m%d-%H%M%S")
        self.path = self.dir / f"run-{ts}-{int((time.time() % 1) * 1000):03d}.jsonl"
        self.event({"type": "start", "ts": time.time(), "goal": redact(goal), "mode": mode, "model": model})

    def event(self, data: dict) -> None:
        if not self.enabled or not self.path:
            return
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(data, ensure_ascii=False) + "\n")
        except OSError:
            pass


def latest_run(runs_dir: str | Path | None = None) -> Path | None:
    d = Path(runs_dir).expanduser() if runs_dir else DEFAULT_RUNS_DIR
    if not d.exists():
        return None
    files = sorted(d.glob("run-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def format_replay(path: Path | None = None) -> str:
    target = path or latest_run()
    if not target or not target.exists():
        return "No recorded runs found."
    lines = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
    out = [f"Run: {target.name}"]
    for ev in lines:
        t = ev.get("type")
        if t == "start":
            out.append(f"  goal: {ev.get('goal')!r}  mode={ev.get('mode')}  model={ev.get('model')}")
        elif t == "instant":
            out.append(f"  [instant] {ev.get('ms', 0):.1f} ms  acts={ev.get('actions')}")
        elif t == "step":
            out.append(
                f"  step {ev.get('step'):>2}: settle={ev.get('settle_ms', 0):>4.0f}ms "
                f"uia={ev.get('uia_ms', 0):>3.0f}ms "
                f"ttfa={ev.get('ttfa_ms', 0):>4.0f}ms "
                f"llm={ev.get('llm_ms', 0):>4.0f}ms "
                f"exec={ev.get('exec_ms', 0):>4.0f}ms "
                f"| {ev.get('window', '')[:28]}"
            )
        elif t == "end":
            out.append(f"  result: {ev.get('status')} — {ev.get('summary')} ({ev.get('total_ms', 0):.0f} ms)")
    return "\n".join(out)
