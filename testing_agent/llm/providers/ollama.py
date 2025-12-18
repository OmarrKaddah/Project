from __future__ import annotations

import asyncio
import json
import urllib.request
from typing import Dict, List, Tuple


class OllamaProvider:
    def __init__(self, model: str, base_url: str = "http://127.0.0.1:11434") -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")

    async def chat(self, *, messages: List[Dict[str, str]], temperature: float = 0.2) -> Tuple[str, Dict[str, int]]:
        payload = {"model": self.model, "messages": messages, "options": {"temperature": temperature}, "stream": False}
        data = await asyncio.to_thread(self._chat_sync, payload)

        text = (data.get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        tokens_in = int(usage.get("prompt_eval_count") or 0)
        tokens_out = int(usage.get("eval_count") or 0)
        return text, {"tokens_in": tokens_in, "tokens_out": tokens_out}

    def _chat_sync(self, payload: Dict[str, object]) -> Dict[str, object]:
        req = urllib.request.Request(
            url=f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            raise RuntimeError(
                "Failed to call Ollama. Start Ollama and ensure it listens on http://127.0.0.1:11434."
            ) from e

