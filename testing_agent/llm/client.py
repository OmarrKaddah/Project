import os
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from testing_agent.llm.providers.gemini import GeminiProvider
from testing_agent.llm.providers.huggingface import HuggingFaceProvider
from testing_agent.llm.providers.mock import MockProvider
from testing_agent.llm.providers.ollama import OllamaProvider


@dataclass
class LLMClient:
    provider_name: str
    model_name: str
    _provider: Any

    @staticmethod
    def from_env() -> "LLMClient":
        provider = os.environ.get("LLM_PROVIDER", "mock").strip().lower()
        if provider == "ollama":
            print("Using Ollama provider.")
            model = os.environ.get("OLLAMA_MODEL", "llama3.1").strip()
            base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip()
            return LLMClient(provider_name="ollama", model_name=model, _provider=OllamaProvider(model=model, base_url=base_url))
        if provider == "gemini":
            print("Using Gemini provider.")
            api_key = os.environ.get("GEMINI_API_KEY", "").strip()
            model = os.environ.get("GEMINI_MODEL", "gemini-1.5-flash").strip()
            if not api_key:
                raise RuntimeError("LLM_PROVIDER=gemini requires GEMINI_API_KEY.")
            return LLMClient(provider_name="gemini", model_name=model, _provider=GeminiProvider(model=model, api_key=api_key))
        if provider in {"hf", "huggingface"}:
            print("Using Hugging Face provider.")
            model = os.environ.get("HF_MODEL", "").strip()
            token = os.environ.get("HF_TOKEN", "").strip()
            base_url = os.environ.get("HF_BASE_URL", "https://api-inference.huggingface.co").strip()
            if not model:
                raise RuntimeError("LLM_PROVIDER=huggingface requires HF_MODEL (e.g. mistralai/Mistral-7B-Instruct-v0.2).")
            if not token:
                raise RuntimeError("LLM_PROVIDER=huggingface requires HF_TOKEN (Hugging Face access token).")
            return LLMClient(
                print("Using Hugging Face provider."),
                provider_name="huggingface",
                model_name=model,
                _provider=HuggingFaceProvider(model=model, token=token, base_url=base_url),
            )
        return LLMClient(provider_name="mock", model_name="mock", _provider=MockProvider())

    async def chat(self, *, messages: List[Dict[str, str]], temperature: float = 0.2) -> Tuple[str, Dict[str, int]]:
        return await self._provider.chat(messages=messages, temperature=temperature)
