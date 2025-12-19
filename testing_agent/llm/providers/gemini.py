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
        usage = _extract_usage(data)
        return text, usage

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
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else "No error details"
            raise RuntimeError(f"Gemini API HTTP {e.code} error: {error_body}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"Network error calling Gemini: {str(e.reason)}") from e
        except Exception as e:
            raise RuntimeError(f"Failed to call Gemini: {type(e).__name__}: {str(e)}") from e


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


def _extract_usage(data: Dict[str, object]) -> Dict[str, int]:
    """Extract actual token usage from Gemini API response."""
    try:
        usage_metadata = data.get("usageMetadata") or {}
        prompt_tokens = usage_metadata.get("promptTokenCount", 0)
        completion_tokens = usage_metadata.get("candidatesTokenCount", 0)
        
        return {
            "tokens_in": int(prompt_tokens),
            "tokens_out": int(completion_tokens),
        }
    except Exception:
        # Fallback to estimation if API doesn't return usage
        return {"tokens_in": 0, "tokens_out": 0}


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



