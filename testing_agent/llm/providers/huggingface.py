from __future__ import annotations

import asyncio
import json
import urllib.request
from typing import Dict, List, Tuple


class HuggingFaceProvider:
    """
    Uses Hugging Face Inference API "text-generation" style endpoint:
      POST /models/{model}
      { "inputs": "<prompt>", "parameters": { ... } }

    Pick an instruction-tuned text-generation model for best results.
    """

    def __init__(self, *, model: str, token: str, base_url: str = "https://api-inference.huggingface.co") -> None:
        self.model = model
        self.token = token
        self.base_url = base_url.rstrip("/")

    async def chat(self, *, messages: List[Dict[str, str]], temperature: float = 0.2) -> Tuple[str, Dict[str, int]]:
        prompt = _messages_to_prompt(messages)
        data = await asyncio.to_thread(self._generate_sync, prompt, temperature)
        text = _extract_text(data)
        return text, {"tokens_in": _estimate_tokens(prompt), "tokens_out": _estimate_tokens(text)}

    def _generate_sync(self, prompt: str, temperature: float):
        url = f"{self.base_url}/models/{self.model}"
        payload = {
            "inputs": prompt,
            "parameters": {
                "temperature": float(temperature),
                "max_new_tokens": 800,
                "return_full_text": False,
            },
        }
        req = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except Exception as e:
            raise RuntimeError("Failed to call Hugging Face Inference API. Check HF_TOKEN/HF_MODEL and network access.") from e


def _extract_text(data) -> str:
    # Common responses:
    # - [{ "generated_text": "..." }]
    # - { "error": "...", ... }
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return (data[0].get("generated_text") or "").strip()
    if isinstance(data, dict):
        if data.get("generated_text"):
            return str(data.get("generated_text")).strip()
        if data.get("error"):
            raise RuntimeError(str(data.get("error")))
    return ""


def _messages_to_prompt(messages: List[Dict[str, str]]) -> str:
    chunks = []
    for m in messages:
        role = (m.get("role") or "user").strip()
        content = (m.get("content") or "").strip()
        if not content:
            continue
        chunks.append(f"{role.upper()}:\n{content}\n")
    # Encourage JSON-only output for our use-case.
    chunks.append("ASSISTANT:\nReturn ONLY valid JSON.\n")
    return "\n".join(chunks).strip()


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text) / 4))

