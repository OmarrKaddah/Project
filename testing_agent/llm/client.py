import os
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from testing_agent.llm.providers.gemini import GeminiProvider


@dataclass
class LLMClient:
    provider_name: str
    model_name: str
    _provider: Any

    @staticmethod
    def from_env() -> "LLMClient":
        provider = os.environ.get("LLM_PROVIDER", "gemini").strip().lower()
        if provider == "gemini":
            print("Using Gemini provider.")
            api_key = os.environ.get("GEMINI_API_KEY", "").strip()
            model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
            if not api_key:
                raise RuntimeError("LLM_PROVIDER=gemini requires GEMINI_API_KEY.")
            return LLMClient(provider_name="gemini", model_name=model, _provider=GeminiProvider(model=model, api_key=api_key))
        
        raise RuntimeError(f"Unsupported LLM_PROVIDER: {provider}. Only 'gemini' is supported.")

    async def chat(self, *, messages: List[Dict[str, str]], temperature: float = 0.2) -> Tuple[str, Dict[str, int]]:
        return await self._provider.chat(messages=messages, temperature=temperature)
