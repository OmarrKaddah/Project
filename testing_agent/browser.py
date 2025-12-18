import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from playwright.async_api import Browser, BrowserContext, Page, async_playwright


@dataclass
class BrowserManager:
    artifacts_dir: Path
    _playwright: any = None
    _browser: Optional[Browser] = None
    _context: Optional[BrowserContext] = None
    _page: Optional[Page] = None

    @property
    def page(self) -> Page:
        if not self._page:
            raise RuntimeError("Browser not started. Call start() first.")
        return self._page

    async def start(self) -> Page:
        if self._page:
            return self._page

        headless = os.environ.get("HEADLESS", "0").strip() in {"1", "true", "True", "yes", "YES"}
        browser_name = os.environ.get("BROWSER", "chromium").strip().lower()

        self._playwright = await async_playwright().start()
        browser_type = getattr(self._playwright, browser_name, None)
        if browser_type is None:
            raise ValueError(f"Unknown browser: {browser_name}")

        self._browser = await browser_type.launch(headless=headless)
        self._context = await self._browser.new_context(viewport={"width": 1280, "height": 800})
        self._page = await self._context.new_page()
        return self._page

    async def close(self) -> None:
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

