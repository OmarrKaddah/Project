from __future__ import annotations

from playwright.sync_api import sync_playwright


class PlaywrightRunner:
    def __init__(self, headless: bool = False):
        self.headless = headless
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

    @property
    def page(self):
        return self._page

    def start(self):
        if self._playwright is not None:
            return

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self.headless)
        self._context = self._browser.new_context()
        self._page = self._context.new_page()

    def explore(self, url: str):
        self.start()

        self._page.goto(url, timeout=60000, wait_until="domcontentloaded")
        self._page.wait_for_load_state("networkidle")
        return self._page

    def screenshot_bytes(self, *, full_page: bool = False) -> bytes | None:
        if self._page is None:
            return None
        return self._page.screenshot(full_page=full_page, type="jpeg", quality=60)

    def close(self):
        try:
            if self._context is not None:
                self._context.close()
        finally:
            self._context = None

        try:
            if self._browser is not None:
                self._browser.close()
        finally:
            self._browser = None

        try:
            if self._playwright is not None:
                self._playwright.stop()
        finally:
            self._playwright = None
            self._page = None
