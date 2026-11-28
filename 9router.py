"""9router.py — Login ke dashboard Codex & ambil OAuth URL."""
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from proxy_helper import pick_random_proxy, playwright_proxy, mask_proxy

BASE_URL  = "https://ai.dankastur.com"
PASSWORD  = "aaa"
CODEX_URL = f"{BASE_URL}/dashboard/providers/codex"


def is_in_viewport(loc):
    try:
        return loc.evaluate("""
            el => { const r = el.getBoundingClientRect();
                return r.top >= 0 && r.left >= 0
                    && r.bottom <= innerHeight && r.right <= innerWidth
                    && r.width > 0 && r.height > 0; }
        """)
    except Exception:
        return False


def find_add_button(page):
    loc = page.locator('button.bg-brand-500:has-text("Add")')
    if loc.count() > 0:
        return loc.first

    loc = page.get_by_role("button", name="add Add", exact=True)
    if loc.count() > 0:
        return loc.first

    loc = page.locator('button:has(span.material-symbols-outlined:text-is("add"))')
    loc = loc.filter(has_not=page.locator('span:text-is("playlist_add")'))
    loc = loc.filter(has_not=page.locator(':text-is("Add Model")'))
    return loc.first


def scroll_and_click_add(page):
    print("[5] Cari tombol 'Add'...")
    page.wait_for_load_state("networkidle", timeout=15000)
    page.wait_for_timeout(500)

    add_btn = find_add_button(page)
    add_btn.wait_for(state="attached", timeout=10000)
    print(f"    ✓ Ketemu ({add_btn.evaluate('el => el.className').split()[:1]}...)")

    if not is_in_viewport(add_btn):
        try:
            add_btn.scroll_into_view_if_needed(timeout=3000)
        except PWTimeout:
            pass

    if not is_in_viewport(add_btn):
        add_btn.evaluate("el => el.scrollIntoView({block:'nearest', inline:'nearest'})")
        page.wait_for_timeout(300)

    if not is_in_viewport(add_btn):
        for _ in range(20):
            page.mouse.wheel(0, 200)
            page.wait_for_timeout(150)
            if is_in_viewport(add_btn):
                break

    add_btn.click(timeout=10000)
    print("    ✓ Add diklik")


def main():
    proxy_url = pick_random_proxy()
    proxy_settings = playwright_proxy(proxy_url)
    print(f"[PROXY] {mask_proxy(proxy_url)}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, slow_mo=100)

        ctx_kwargs = {"permissions": ["clipboard-read", "clipboard-write"]}
        if proxy_settings:
            ctx_kwargs["proxy"] = proxy_settings
        ctx = browser.new_context(**ctx_kwargs)
        page = ctx.new_page()

        page.goto(f"{BASE_URL}/login", wait_until="networkidle")
        page.fill('input[placeholder="Enter password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_url("**/dashboard**", timeout=15000)
        print("✓ Login sukses")

        page.goto(CODEX_URL, wait_until="networkidle")
        scroll_and_click_add(page)

        url_input = page.wait_for_selector(
            'input[readonly][value*="oauth/authorize"]', timeout=15000
        )
        print("\n=== OAuth URL ===")
        print(url_input.input_value())

        input("\nEnter untuk tutup...")
        browser.close()


if __name__ == "__main__":
    main()