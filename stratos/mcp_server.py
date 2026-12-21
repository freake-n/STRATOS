"""Minimal MCP stdio server exposing STRATOS desktop capabilities to external agents."""
from __future__ import annotations

import json
import sys

from .redact import redact

TOOLS = [
    {
        "name": "stratos_observe",
        "description": "Read active window title, screen size, cursor position, and Windows UI Automation elements.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "stratos_act",
        "description": "Execute one or more STRATOS actions through SafetyPolicy (e.g. click, type, key, open, url, scroll, highlight).",
        "inputSchema": {
            "type": "object",
            "properties": {"actions": {"type": "array", "items": {"type": "object"}}},
            "required": ["actions"],
        },
    },
    {
        "name": "stratos_run",
        "description": "Run a natural-language desktop goal via the STRATOS agent loop.",
        "inputSchema": {
            "type": "object",
            "properties": {"goal": {"type": "string"}},
            "required": ["goal"],
        },
    },
    {
        "name": "stratos_highlight",
        "description": "Draw a visual highlight/callout on screen without clicking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "el": {"type": "integer"},
                "label": {"type": "string"},
                "duration": {"type": "number"},
            },
        },
    },
]


def _reply(msg_id, result=None, error=None) -> None:
    payload: dict = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def serve_stdio(agent, screen, uia, title_fn) -> int:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            continue
        mid = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}

        if method == "initialize":
            _reply(mid, {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "stratos", "version": "0.2.0"},
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _reply(mid, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            try:
                text = _handle_tool(name, args, agent, screen, uia, title_fn)
                _reply(mid, {"content": [{"type": "text", "text": redact(text)}]})
            except Exception as e:  # noqa: BLE001
                _reply(mid, {"isError": True, "content": [{"type": "text", "text": redact(str(e))}]})
        elif mid is not None:
            _reply(mid, error={"code": -32601, "message": f"Unknown method: {method}"})
    return 0


def _handle_tool(name: str, args: dict, agent, screen, uia, title_fn) -> str:
    if name == "stratos_observe":
        frame = screen.snapshot()
        els = uia.snapshot(screen) if uia else []
        return json.dumps({
            "window": title_fn(),
            "screen": {"width": screen.mon["width"], "height": screen.mon["height"],
                       "frame_width": frame.width, "frame_height": frame.height},
            "elements": els,
        }, ensure_ascii=False)
    if name == "stratos_act":
        acts = args.get("actions") or []
        els = uia.snapshot(screen) if uia else []
        el_map = {e["id"]: e for e in els}
        title = title_fn()
        results = []
        for act in acts:
            v = agent.policy.assess(act, window=title, mode=agent.mode)
            if v.level != "allow":
                results.append({"action": act, "status": v.level, "reason": v.reason})
                break
            res = agent.executor.run(act, el_map)
            results.append({"action": act, "ok": res.ok, "note": res.note})
        return json.dumps({"results": results}, ensure_ascii=False)
    if name == "stratos_run":
        res = agent.run(str(args.get("goal", "")))
        return json.dumps({"status": res.status, "summary": res.summary, "steps": res.steps}, ensure_ascii=False)
    if name == "stratos_highlight":
        els = uia.snapshot(screen) if uia else []
        el_map = {e["id"]: e for e in els}
        act = {"a": "highlight", **{k: v for k, v in args.items() if v is not None}}
        res = agent.executor.run(act, el_map)
        return json.dumps({"ok": res.ok, "note": res.note}, ensure_ascii=False)
    raise ValueError(f"Unknown tool: {name}")
