"""
Startup script that ensures correct asyncio event loop policy before starting uvicorn.
This is required for Playwright to work on Windows with Python 3.13+.
"""
import asyncio
import os
import sys

# MUST be set before any other imports that might create event loops
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import uvicorn

if __name__ == "__main__":
    # Set environment variables
    os.environ.setdefault("LLM_PROVIDER", "gemini")
    os.environ.setdefault("GEMINI_MODEL", "gemini-2.5-flash")
    
    # Require API key
    if not os.environ.get("GEMINI_API_KEY"):
        print("ERROR: GEMINI_API_KEY environment variable is required")
        sys.exit(1)
    
    # Run uvicorn with asyncio loop (not uvloop)
    # Disable reload to avoid subprocess issues with event loop policy
    uvicorn.run(
        "testing_agent.server:create_app",
        factory=True,
        host="127.0.0.1",
        port=8000,
        reload=False,  # Disabled: reloader subprocess doesn't inherit asyncio policy
        loop="asyncio"  # Force asyncio, not uvloop
    )
