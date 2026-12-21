"""Minimal OpenAI-compatible chat client (Gemini Web2API, Ollama, LM Studio, OpenRouter, ...)."""
from __future__ import annotations

import base64
import json
from typing import Iterator

import httpx


class LLMError(RuntimeError):
    pass


def image_part(jpeg: bytes) -> dict:
    b64 = base64.b64encode(jpeg).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


class LLMClient:
    def __init__(self, cfg, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        self._http = httpx.Client(
            base_url=str(cfg.base_url).rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(float(cfg.timeout), connect=5.0),
            transport=transport,
        )

    def _payload(self, messages: list[dict], stream: bool) -> dict:
        return {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": float(self.cfg.temperature),
            "max_tokens": int(self.cfg.max_tokens),
            "stream": stream,
        }

    def models(self) -> list[str]:
        r = self._http.get("/models")
        r.raise_for_status()
        return [m.get("id", "?") for m in r.json().get("data", [])]

    def complete(self, messages: list[dict]) -> str:
        try:
            r = self._http.post("/chat/completions", json=self._payload(messages, False))
        except httpx.HTTPError as e:
            raise LLMError(str(e)) from e
        if r.status_code >= 400:
            raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
        try:
            return r.json()["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError(f"bad response: {r.text[:300]}") from e

    def stream(self, messages: list[dict]) -> Iterator[str]:
        """Yield text deltas. Falls back to a single chunk if the server ignores stream=true."""
        if not self.cfg.stream:
            yield self.complete(messages)
            return
        yielded = False
        raw: list[str] = []
        try:
            with self._http.stream(
                "POST", "/chat/completions", json=self._payload(messages, True)
            ) as r:
                if r.status_code >= 400:
                    r.read()
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    if not line.startswith("data:"):
                        raw.append(line)
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                        delta = (obj.get("choices") or [{}])[0].get("delta", {}).get("content")
                    except (ValueError, AttributeError):
                        continue
                    if delta:
                        yielded = True
                        yield delta
        except httpx.HTTPError as e:
            raise LLMError(str(e)) from e
        if not yielded and raw:
            try:
                body = json.loads("".join(raw))
                text = body["choices"][0]["message"]["content"] or ""
                if text:
                    yield text
            except (ValueError, KeyError, IndexError):
                pass
