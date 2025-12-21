"""
Langfuse integration for LLM observability and tracing.

Provides a singleton client and context management for tracking
LLM calls across the entire test generation pipeline.
"""

import os
from typing import Optional
from langfuse import Langfuse


_client: Optional[Langfuse] = None


def get_langfuse_client() -> Optional[Langfuse]:
    """
    Get or create Langfuse client singleton.
    
    Returns None if Langfuse is not configured (missing env vars).
    This allows the system to work without Langfuse if not needed.
    """
    global _client
    
    if _client is not None:
        return _client
    
    # Check if Langfuse is configured
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    host = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")
    
    if not secret_key or not public_key:
        return None
    
    _client = Langfuse(
        secret_key=secret_key,
        public_key=public_key,
        host=host,
    )
    
    return _client


def is_langfuse_enabled() -> bool:
    """Check if Langfuse is configured and enabled."""
    return get_langfuse_client() is not None


def flush_langfuse():
    """Flush any pending Langfuse events (useful for testing/shutdown)."""
    client = get_langfuse_client()
    if client:
        client.flush()
