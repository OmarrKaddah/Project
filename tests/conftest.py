import pytest


@pytest.fixture(autouse=True)
def set_playwright_timeouts(page):
    # Increase default action/locator timeout for slower pages.
    page.set_default_timeout(60_000)
