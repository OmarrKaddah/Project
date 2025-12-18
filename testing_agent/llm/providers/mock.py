from __future__ import annotations

import json
from typing import Dict, List, Tuple


class MockProvider:
    async def chat(self, *, messages: List[Dict[str, str]], temperature: float = 0.2) -> Tuple[str, Dict[str, int]]:
        last = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last = m.get("content", "")
                break
        reply = {
            "note": "LLM_PROVIDER=mock (deterministic fallback). Configure LLM_PROVIDER=ollama for a local model.",
            "echo_of_last_user_message": last[:400],
        }
        text = json.dumps(reply, indent=2)
        tokens_in = max(1, int(sum(len(m.get("content", "")) for m in messages) / 4))
        tokens_out = max(1, int(len(text) / 4))
        return text, {"tokens_in": tokens_in, "tokens_out": tokens_out}

