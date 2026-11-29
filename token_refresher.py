"""token_refresher.py — Refresh accessToken + idToken via browser."""
import asyncio
import os

from playwright.async_api import async_playwright

from config import config
from proxy_helper import (
    pick_random_proxy,
    playwright_proxy,
    mask_proxy,
    is_proxy_enabled,
)
from token_store import find_token, upsert_token


async def refresh_token_via_browser(email: str, browser=None,
                                      headless: bool = None,
                                      proxy_url: str = None) -> dict | None:
    entry = find_token(email)
    if not entry:
        print(f"[REFRESH] Token untuk {email} tidak ada di tokens.json")
        return None

    from token_store import is_expired
    if not is_expired(entry.get("expires")):
        print(f"[REFRESH] Token {email} masih valid, skip refresh")
        return entry

    print(f"[REFRESH] Token {email} expired, refresh via browser...")

    if proxy_url is None and is_proxy_enabled():
        proxy_url = pick_random_proxy(config.PROXY_FILE) or (config.PROXY or None)
    proxy_settings = playwright_proxy(proxy_url)
    if proxy_settings:
        print(f"[REFRESH] proxy: {mask_proxy(proxy_url)}")

    own_browser = False
    if browser is None:
        p = await async_playwright().start()
        headless_mode = headless if headless is not None else config.HEADLESS
        launch_kwargs = {
            "headless": headless_mode,
            "args": [
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
            ],
        }
        if config.BROWSER_CHANNEL and config.BROWSER_CHANNEL.lower() != "chromium":
            launch_kwargs["channel"] = config.BROWSER_CHANNEL
        browser = await p.chromium.launch(**launch_kwargs)
        own_browser = True

    context = None
    try:
        ctx_kwargs = {"viewport": {"width": 1280, "height": 900}, "locale": "en-US"}
        if proxy_settings:
            ctx_kwargs["proxy"] = proxy_settings
        context = await browser.new_context(**ctx_kwargs)
        page = await context.new_page()

        print(f"[REFRESH] Buka chatgpt.com...")
        await page.goto(config.CHATGPT_URL, wait_until="networkidle")
        await asyncio.sleep(3)

        if "/auth" in page.url:
            print(f"[REFRESH] Cookie expired — perlu login ulang manual")
            return None

        session = await page.evaluate("""async () => {
            try {
                const r = await fetch('/api/auth/session', {
                    credentials: 'same-origin', cache: 'no-store'
                });
                return r.ok ? await r.json() : null;
            } catch (e) { return { _error: e.message }; }
        }""")

        if not session or not session.get("accessToken"):
            print(f"[REFRESH] Gagal ekstrak session")
            return None

        entry = upsert_token(email, session)
        print(f"[REFRESH] ✓ Token {email} di-refresh")
        print(f"[REFRESH]   accessToken: {session['accessToken'][:20]}...")
        print(f"[REFRESH]   idToken    : {(session.get('idToken') or '')[:20]}...")
        print(f"[REFRESH]   expires    : {session.get('expires')}")
        return session

    except Exception as e:
        print(f"[REFRESH] Error: {e}")
        return None
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass
        if own_browser:
            try:
                await browser.close()
            except Exception:
                pass


async def refresh_all_tokens(filter_word: str = "",
                               headless: bool = None) -> dict:
    from token_store import load_tokens, is_expired

    tokens = load_tokens()
    filt = filter_word.lower()
    targets = [
        t for t in tokens
        if (not filt or filt in t.get("email", "").lower())
        and is_expired(t.get("expires"))
    ]

    if not targets:
        print("[REFRESH] Tidak ada token expired yang perlu di-refresh")
        return {"refreshed": 0, "failed": 0, "skipped": len(tokens)}

    print(f"[REFRESH] {len(targets)} token expired, refresh via browser...")

    refreshed = 0
    failed = 0

    async with async_playwright() as p:
        launch_kwargs = {
            "headless": headless if headless is not None else config.HEADLESS,
            "args": [
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
            ],
        }
        if config.BROWSER_CHANNEL and config.BROWSER_CHANNEL.lower() != "chromium":
            launch_kwargs["channel"] = config.BROWSER_CHANNEL
        browser = await p.chromium.launch(**launch_kwargs)

        try:
            for t in targets:
                email = t.get("email", "?")
                print(f"\n[REFRESH] {email}")
                result = await refresh_token_via_browser(
                    email, browser=browser
                )
                if result:
                    refreshed += 1
                else:
                    failed += 1
                await asyncio.sleep(2)
        finally:
            await browser.close()

    return {
        "refreshed": refreshed,
        "failed": failed,
        "skipped": len(tokens) - len(targets),
    }