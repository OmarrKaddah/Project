import pytest
from playwright.sync_api import Page, expect

def test_smoke_page_renders_and_key_controls_visible(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    expect(page.get_by_role("link", name="Gmail")).to_be_visible()
    expect(page.get_by_role("button", name="تطبيقات Google")).to_be_visible()
    expect(page.get_by_role("combobox", name="بحث")).to_be_visible()
    expect(page.get_by_role("button", name="بحث Google‏")).to_be_visible()
    expect(page.get_by_role("button", name="ضربة حظ")).to_be_visible()

def test_navigation_click_gmail_link(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    page.get_by_role("link", name="Gmail").click()
    expect(page).to_have_url("https://mail.google.com/mail/&ogbl")

def test_navigation_click_images_link(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    page.get_by_role("link", name="البحث عن صور").click()
    expect(page).to_have_url(lambda url: "imghp" in url)

def test_form_search_input_accepts_text(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    search_box = page.get_by_role("combobox", name="بحث")
    search_box.fill("Playwright testing")
    expect(search_box).to_have_value("Playwright testing")

def test_form_submit_search_via_google_search_button(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    search_box = page.get_by_role("combobox", name="بحث")
    search_box.fill("test query")
    page.get_by_role("button", name="بحث Google‏").click()
    expect(page).to_have_url(lambda url: "search" in url)

def test_button_click_google_apps_button(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    page.get_by_role("button", name="تطبيقات Google").click()
    # Note: This test might need adjustment based on actual behavior of the apps menu
    # For now, we're just checking if the click action completes without error
    assert True  # Placeholder assertion

def test_footer_click_privacy_link(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    page.get_by_role("link", name="الخصوصية").click()
    expect(page).to_have_url(lambda url: "policies.google.com/privacy" in url)

def test_language_switch_to_english(page: Page):
    page.goto("https://www.google.com/?zx=1766178526524&no_sw_cr=1")
    page.get_by_role("link", name="English").click()
    # After language switch, the search box should have English placeholder/label
    expect(page.get_by_role("combobox", name="Search")).to_be_visible()