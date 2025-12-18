from __future__ import annotations

import asyncio
import json
import urllib.request
from typing import Dict, List, Tuple


class GeminiProvider:
    def __init__(self, *, model: str, api_key: str) -> None:
        self.model = model
        self.api_key = api_key

    async def chat(self, *, messages: List[Dict[str, str]], temperature: float = 0.2) -> Tuple[str, Dict[str, int]]:
        prompt = _messages_to_prompt(messages)
        data = await asyncio.to_thread(self._generate_sync, prompt, temperature)
        text = _extract_text(data)
        return text, {"tokens_in": _estimate_tokens(prompt), "tokens_out": _estimate_tokens(text)}

    def _generate_sync(self, prompt: str, temperature: float) -> Dict[str, object]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": float(temperature)},
        }
        req = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            raise RuntimeError("Failed to call Gemini. Check GEMINI_API_KEY and network access.") from e


def _extract_text(data: Dict[str, object]) -> str:
    try:
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        content = (candidates[0] or {}).get("content") or {}
        parts = content.get("parts") or []
        texts = [p.get("text") for p in parts if isinstance(p, dict) and p.get("text")]
        return "\n".join(texts).strip()
    except Exception:
        return ""


def _messages_to_prompt(messages: List[Dict[str, str]]) -> str:
    # Keep it simple and robust across providers: a single instruction-style prompt.
    chunks = []
    for m in messages:
        role = (m.get("role") or "user").strip()
        content = (m.get("content") or "").strip()
        if not content:
            continue
        chunks.append(f"{role.upper()}:\n{content}\n")
    return "\n".join(chunks).strip()


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text) / 4))

