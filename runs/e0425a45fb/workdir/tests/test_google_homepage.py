import pytest
from playwright.sync_api import Page, expect

def test_smoke_test_main_page_elements(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Verify search input (el_0012) is visible and enabled
    search_input = page.get_by_role("combobox", name="بحث")
    expect(search_input).to_be_visible()
    expect(search_input).to_be_enabled()
    
    # Verify 'Google Search' button (el_0027) is visible and enabled
    google_search_btn = page.get_by_role("button", name="بحث Google‏")
    expect(google_search_btn).to_be_visible()
    expect(google_search_btn).to_be_enabled()
    
    # Verify "I'm Feeling Lucky" button (el_0028) is visible and enabled
    lucky_btn = page.get_by_role("button", name="ضربة حظ")
    expect(lucky_btn).to_be_visible()
    expect(lucky_btn).to_be_enabled()

def test_search_input_and_submit(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Type "Playwright" into search box (el_0012)
    search_input = page.get_by_role("combobox", name="بحث")
    search_input.fill("Playwright")
    
    # Click 'Google Search' button (el_0027)
    google_search_btn = page.get_by_role("button", name="بحث Google‏")
    google_search_btn.click()

def test_navigation_links(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Click Gmail link (el_0001)
    gmail_link = page.get_by_role("link", name="Gmail")
    gmail_link.click()
    expect(page).to_have_url(lambda url: "mail.google.com" in url)
    page.go_back()
    
    # Click Images link (el_0002)
    images_link = page.get_by_role("link", name="البحث عن صور")
    images_link.click()
    expect(page).to_have_url(lambda url: "imghp" in url)
    page.go_back()
    
    # Click English language link (el_0033)
    english_link = page.get_by_role("link", name="English")
    english_link.click()
    expect(page).to_have_url(lambda url: "hl=en" in url)

def test_footer_links(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Click About link (el_0034)
    about_link = page.get_by_role("link", name="لمحة")
    about_link.click()
    expect(page).to_have_url(lambda url: "about.google.com" in url)
    page.go_back()
    
    # Click Advertising link (el_0035)
    ads_link = page.get_by_role("link", name="الإعلانات")
    ads_link.click()
    expect(page).to_have_url(lambda url: "ads" in url)
    page.go_back()
    
    # Click Privacy link (el_0039)
    privacy_link = page.get_by_role("link", name="الخصوصية")
    privacy_link.click()
    expect(page).to_have_url(lambda url: "policies.google.com/privacy" in url)

def test_settings_menu(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Click Settings button (el_0041)
    settings_btn = page.get_by_role("button", name="الإعدادات")
    settings_btn.click()
    
    # Click Search settings menu item (el_0042)
    search_settings = page.get_by_role("menuitem", name="إعدادات البحث")
    search_settings.click()

def test_image_file_upload_trigger(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Click upload button (el_0006)
    upload_btn = page.get_by_role("button", name="تحميل ملفات أو صور")
    upload_btn.click()
    
    # Verify upload options are visible
    upload_image_option = page.get_by_role("menuitem", name="تحميل صورة")
    upload_file_option = page.get_by_role("menuitem", name="تحميل ملف")
    expect(upload_image_option).to_be_visible()
    expect(upload_file_option).to_be_visible()

def test_ai_mode_button(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Click AI mode button (el_0017)
    ai_mode_btn = page.get_by_role("link", name="وضع AI")
    ai_mode_btn.click()

def test_google_apps_button(page: Page) -> None:
    page.goto("https://www.google.com/?zx=1766177984922&no_sw_cr=1")
    
    # Click Google Apps button (el_0003)
    apps_btn = page.get_by_role("button", name="تطبيقات Google")
    apps_btn.click()
    
    # Verify navigation
    expect(page).to_have_url(lambda url: "about/products" in url)