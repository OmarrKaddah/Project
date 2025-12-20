import re
from playwright.sync_api import expect

def goto(page):
    page.goto("data:text/html;base64,PCFkb2N0eXBlIGh0bWw+PGh0bWw+PGhlYWQ+PHRpdGxlPkRlbW88L3RpdGxlPjwvaGVhZD48Ym9keT4KPGxhYmVsIGZvcj0icSI+UXVlcnk8L2xhYmVsPjxpbnB1dCBpZD0icSIgbmFtZT0icSIgcGxhY2Vob2xkZXI9InNlYXJjaCIgLz4KPGJ1dHRvbiBpZD0iZ28iPkdvPC9idXR0b24+CjwvYm9keT48L2h0bWw+", wait_until='domcontentloaded')
    page.wait_for_load_state('networkidle')

def test_tc_001(page):
    """Smoke: page renders and key control visible"""
    goto(page)
    expect(page.locator("#go")).to_be_visible()

def test_tc_003(page):
    """Form: input accepts typing"""
    goto(page)
    page.locator("#q").fill("test value")
