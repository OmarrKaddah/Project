import importlib.util
import os

import pytest


def _has_pytest_playwright() -> bool:
    return importlib.util.find_spec("pytest_playwright") is not None


if not _has_pytest_playwright():
    from playwright.sync_api import sync_playwright

    @pytest.fixture()
    def page():
        headless = os.environ.get("HEADLESS", "1").strip().lower() in {"1", "true", "yes"}
        browser_name = os.environ.get("BROWSER", "chromium").strip().lower()
        with sync_playwright() as p:
            browser_type = getattr(p, browser_name, None)
            if browser_type is None:
                raise ValueError(f"Unknown browser: {browser_name}")
            browser = browser_type.launch(headless=headless)
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()
            yield page
            context.close()
            browser.close()

