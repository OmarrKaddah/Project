from __future__ import annotations

"""
Hugging Face Router (OpenAI-compatible) client + tolerant JSON extraction.

Why this exists:
- Phase 2/3 rely on LLMs producing structured JSON.
- Many models sometimes output "JSON-ish" text (extra prose, trailing commas, semicolons,
  raw newlines inside strings, single quotes, etc.).
- This module requests JSON mode when supported, then applies a small set of pragmatic
  repairs/parsing fallbacks to avoid hard failures and allow the app to continue.
"""

import ast
import json
import os
import re
from dataclasses import dataclass
from typing import Any

import httpx
from langfuse import observe

from .langfuse_client import is_langfuse_enabled, get_langfuse_client

DEFAULT_BASE_URL = "https://router.huggingface.co/v1"
DEFAULT_MODEL = "Qwen/Qwen3-Coder-480B-A35B-Instruct"
JSON_OBJECT_RESPONSE_FORMAT: dict[str, Any] = {"type": "json_object"}


@dataclass(frozen=True)
class LLMUsage:
    """Token usage returned by OpenAI-compatible APIs (when provided)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class LLMJsonError(ValueError):
    """
    Raised when the LLM response cannot be parsed as a JSON object.

    `raw_text` stores the unmodified model output for debugging or repair attempts.
    """

    def __init__(self, message: str, *, raw_text: str):
        super().__init__(message)
        self.raw_text = raw_text


class HuggingFaceRouterClient:
    """
    Minimal client for Hugging Face Router's OpenAI-compatible API.
    Docs: https://router.huggingface.co/
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_s: float = 180.0,  # Increased to 3 minutes for large models
    ):
        self.api_key = api_key or os.environ.get("HF_TOKEN")
        resolved_base_url = base_url or os.environ.get("HF_BASE_URL") or DEFAULT_BASE_URL
        self.base_url = resolved_base_url.rstrip("/")
        self.model = model or os.environ.get("HF_MODEL") or DEFAULT_MODEL
        self.timeout_s = timeout_s

    def is_configured(self) -> bool:
        """True when the client has credentials and can make network calls."""
        return bool(self.api_key)

    def chat_completion(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        response_format: dict[str, Any] | None = None,
    ) -> tuple[str, LLMUsage]:
        """
        Call the OpenAI-compatible chat completions endpoint and return the raw content.

        `response_format` is optional. Some providers reject it, so we may retry without it.
        """
        if not self.api_key:
            raise RuntimeError("HF_TOKEN is not set")

        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            payload["response_format"] = response_format

        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(timeout=self.timeout_s) as client:
            data = _post_json_with_optional_response_format_retry(
                client=client,
                url=url,
                headers=headers,
                payload=payload,
                response_format=response_format,
            )

        content = data["choices"][0]["message"]["content"]
        usage_obj = data.get("usage") or {}
        usage = LLMUsage(
            prompt_tokens=int(usage_obj.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage_obj.get("completion_tokens", 0) or 0),
            total_tokens=int(usage_obj.get("total_tokens", 0) or 0),
        )
        return content, usage

    def chat_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float = 0.2,
        max_tokens: int = 1200,
        parent_observation_id: str | None = None,
    ) -> tuple[dict[str, Any], LLMUsage]:
        """
        Same as `chat_completion`, but expects a JSON object and parses it.

        Raises `LLMJsonError` if parsing fails.
        
        Args:
            parent_observation_id: Optional parent span/trace ID for nesting in Langfuse
        """
        # Track with Langfuse if enabled (with strict timeout to prevent blocking)
        generation = None
        try:
            langfuse_client = get_langfuse_client()
            if langfuse_client:
                import threading
                def create_generation():
                    nonlocal generation
                    kwargs = {
                        "as_type": "generation",
                        "name": "llm_chat_json",
                        "model": self.model,
                        "input": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user},
                        ],
                        "metadata": {
                            "temperature": temperature,
                            "max_tokens": max_tokens,
                            "response_format": "json_object",
                        },
                    }
                    # Add parent relationship if provided
                    if parent_observation_id:
                        kwargs["parent_observation_id"] = parent_observation_id
                    
                    generation = langfuse_client.start_observation(**kwargs)
                
                # Run Langfuse creation in thread with 2s timeout
                thread = threading.Thread(target=create_generation)
                thread.daemon = True
                thread.start()
                thread.join(timeout=2.0)
        except Exception:
            generation = None
        
        content = ""
        try:
            content, usage = self.chat_completion(
                system=system,
                user=user,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=JSON_OBJECT_RESPONSE_FORMAT,
            )
            
            # Check if content is empty or whitespace-only
            if not content or not content.strip():
                raise ValueError("LLM returned empty response")
            
            parsed_json = _extract_json_object(content)
            
            # Update Langfuse in background thread (non-blocking)
            if generation:
                def update_langfuse():
                    try:
                        generation.update(
                            output=parsed_json,
                            usage={
                                "input": usage.prompt_tokens,
                                "output": usage.completion_tokens,
                                "total": usage.total_tokens,
                            },
                        )
                        generation.end()
                    except Exception:
                        pass
                
                thread = threading.Thread(target=update_langfuse)
                thread.daemon = True
                thread.start()
            
            return parsed_json, usage
            
        except Exception as e:
            # Log error to Langfuse (background, non-blocking)
            if generation:
                def log_error():
                    try:
                        generation.update(level="ERROR", status_message=str(e))
                        generation.end()
                    except Exception:
                        pass
                
                thread = threading.Thread(target=log_error)
                thread.daemon = True
                thread.start()
            
            if isinstance(e, LLMJsonError):
                raise
            raise LLMJsonError(f"LLM did not return valid JSON: {e}", raw_text=content) from e


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _post_json_with_optional_response_format_retry(
    *,
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    response_format: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    Some OpenAI-compatible servers reject `response_format` (400/422). If so, retry once
    without that field.
    """
    response = client.post(url, headers=headers, json=payload)
    try:
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as e:
        # Provide helpful error messages for common authentication issues
        if e.response.status_code == 403:
            raise RuntimeError(
                "Hugging Face API authentication failed (403 Forbidden). "
                "Please verify your HF_TOKEN in .env is valid and has access to the model. "
                f"Model: {payload.get('model', 'unknown')}"
            ) from e
        elif e.response.status_code == 401:
            raise RuntimeError(
                "Hugging Face API authentication failed (401 Unauthorized). "
                "Please check your HF_TOKEN in .env is set correctly."
            ) from e
        
        # Original retry logic for response_format issues
        if response_format is None or response.status_code not in (400, 422):
            raise

    payload_no_format = dict(payload)
    payload_no_format.pop("response_format", None)
    response = client.post(url, headers=headers, json=payload_no_format)
    
    try:
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as e:
        # Provide helpful error messages for authentication issues on retry too
        if e.response.status_code == 403:
            raise RuntimeError(
                "Hugging Face API authentication failed (403 Forbidden). "
                "Please verify your HF_TOKEN in .env is valid and has access to the model. "
                f"Model: {payload.get('model', 'unknown')}"
            ) from e
        elif e.response.status_code == 401:
            raise RuntimeError(
                "Hugging Face API authentication failed (401 Unauthorized). "
                "Please check your HF_TOKEN in .env is set correctly."
            ) from e
        raise


def _extract_json_object(text: str) -> dict[str, Any]:
    """
    Extract and parse a JSON object from a model response.

    We try a few candidate slices first (e.g. fenced ```json blocks, the first balanced
    {...} object, or the whole text) and then run tolerant parsing on each candidate.
    """
    stripped = text.strip()
    match = _JSON_FENCE_RE.search(stripped)
    if match:
        stripped = match.group(1).strip()

    for candidate in _json_candidates(stripped):
        obj = _loads_lenient_object(candidate)
        if obj is not None:
            return obj

    # If we reach here, all parsing failed - provide helpful debug info
    preview = stripped[:500] if len(stripped) > 500 else stripped
    raise ValueError(
        f"LLM did not return valid JSON object. "
        f"Response preview (first 500 chars):\n{preview}"
    )


_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_BAREWORD_REPLACEMENTS = {
    "true": "True",
    "false": "False",
    "null": "None",
}


def _json_candidates(text: str) -> list[str]:
    """Generate likely JSON substrings from a noisy model output (ordered)."""
    candidates: list[str] = []

    first_obj = _extract_first_balanced_object(text)
    if first_obj is not None:
        candidates.append(first_obj)

    candidates.append(text)

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(text[start : end + 1])

    # De-dupe while preserving order (some paths naturally repeat).
    seen: set[str] = set()
    deduped: list[str] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            deduped.append(c)
    return deduped


def _replace_semicolons_outside_strings(text: str) -> str:
    """
    Some models use `;` where JSON expects `,` between fields.
    Replace semicolons only when not inside a quoted string.
    """
    out: list[str] = []
    in_string: str | None = None
    escape = False
    for ch in text:
        if in_string:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_string:
                in_string = None
            continue

        if ch in ("'", '"'):
            in_string = ch
            out.append(ch)
            continue

        if ch == ";":
            out.append(",")
            continue

        out.append(ch)
    return "".join(out)


def _escape_control_chars_in_strings(text: str) -> str:
    """
    Escape literal control characters that sometimes appear inside LLM "JSON" strings.
    Example: a multiline string with raw newlines inside quotes is invalid JSON.
    """
    out: list[str] = []
    in_string: str | None = None
    escape = False
    for ch in text:
        if in_string:
            if escape:
                out.append(ch)
                escape = False
                continue

            if ch == "\\":
                out.append(ch)
                escape = True
                continue

            if ch == in_string:
                out.append(ch)
                in_string = None
                continue

            if ch == "\n":
                out.append("\\n")
                continue
            if ch == "\r":
                out.append("\\r")
                continue
            if ch == "\t":
                out.append("\\t")
                continue

            out.append(ch)
            continue

        if ch in ("'", '"'):
            in_string = ch
            out.append(ch)
            continue

        out.append(ch)
    return "".join(out)


def _extract_first_balanced_object(text: str) -> str | None:
    """
    Return the first balanced {...} object in the string, respecting quoted strings.
    This tolerates extra garbage after the object.
    """
    start = text.find("{")
    if start == -1:
        return None

    depth = 0
    in_string: str | None = None
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == in_string:
                in_string = None
            continue

        if ch in ("'", '"'):
            in_string = ch
            continue

        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1].strip()

    return None


def _loads_lenient_object(text: str) -> dict[str, Any] | None:
    """
    Parse a dict-like object from text.

    Strategy:
    1) strict JSON
    2) JSON with small repairs (semicolons->commas, escape control chars, trailing commas)
    3) Python literal dict fallback (handles single quotes), via `ast.literal_eval`
    """
    text = text.strip()
    if not text:
        return None

    # 1) Strict JSON
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass

    # 2) Common "json-ish" cleanup (trailing commas / line-ending semicolons)
    cleaned = _replace_semicolons_outside_strings(text)
    cleaned = _escape_control_chars_in_strings(cleaned)
    cleaned = _TRAILING_COMMA_RE.sub(r"\1", cleaned)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass

    # 3) Python-literal fallback (handles single quotes + trailing commas)
    pythonish = cleaned
    for k, v in _BAREWORD_REPLACEMENTS.items():
        pythonish = re.sub(rf"\b{k}\b", v, pythonish)
    try:
        obj = ast.literal_eval(pythonish)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None
