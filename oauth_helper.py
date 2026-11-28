"""
oauth_helper.py — refreshToken & idToken via OAuth Authorization Code + PKCE.
"""
import asyncio
import base64
import hashlib
import json
import os
import secrets
import urllib.parse

import requests
from playwright.async_api import async_playwright

from proxy_helper import (
    pick_random_proxy,
    playwright_proxy,
    requests_proxy,
    mask_proxy,
)

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTH_URL = "https://auth.openai.com/oauth/authorize"
TOKEN_URL = "https://auth.openai.com/oauth/token"
REDIRECT_URI = "http://localhost:1455/auth/callback"
SCOPE = "openid profile email offline_access"


def _generate_pkce():
    code_verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b'=').decode('utf-8')
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode('utf-8')).digest()
    ).rstrip(b'=').decode('utf-8')
    return code_verifier, code_challenge


async def get_tokens_via_oauth(email_hint: str = None, headless: bool = False,
                                proxy_url: str = None):
    code_verifier, code_challenge = _generate_pkce()
    state = secrets.token_urlsafe(16)

    if proxy_url is None:
        proxy_url = pick_random_proxy()
    proxy_settings = playwright_proxy(proxy_url)
    req_proxy = requests_proxy(proxy_url)
    print(f"[OAUTH] proxy: {mask_proxy(proxy_url)}")

    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPE,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    auth_url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"

    print(f"[OAUTH] Buka URL otorisasi...")
    print(f"[OAUTH] Jika browser tidak otomatis, buka manual: {auth_url}")

    auth_code = None

    async with async_playwright() as p:
        launch_kwargs = {"headless": headless}
        browser = await p.chromium.launch(**launch_kwargs)

        ctx_kwargs = {}
        if proxy_settings:
            ctx_kwargs["proxy"] = proxy_settings
        context = await browser.new_context(**ctx_kwargs)
        page = await context.new_page()

        async def handle_response(response):
            nonlocal auth_code
            if REDIRECT_URI in response.url:
                parsed = urllib.parse.urlparse(response.url)
                qs = urllib.parse.parse_qs(parsed.query)
                if "code" in qs:
                    auth_code = qs["code"][0]
                    print(f"[OAUTH] ✓ Authorization code diterima.")
                elif "error" in qs:
                    print(f"[OAUTH] ✗ Error: {qs.get('error_description', qs['error'])}")

        page.on("response", handle_response)

        try:
            await page.goto(auth_url, wait_until="domcontentloaded")

            print("\n" + "="*60)
            print("INTERAKSI DIPERLUKAN:")
            print("1. Login ke akun ChatGPT kamu di browser yang terbuka.")
            print("2. Klik 'Authorize' / 'Allow' jika diminta.")
            print("="*60 + "\n")

            for _ in range(180):
                if auth_code:
                    break
                await asyncio.sleep(1)

            if not auth_code:
                raise TimeoutError("Authorization code tidak diterima (timeout).")

        finally:
            await context.close()
            await browser.close()

    print("[OAUTH] Menukar code dengan token...")
    payload = {
        "grant_type": "authorization_code",
        "code": auth_code,
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "code_verifier": code_verifier,
    }
    resp = requests.post(TOKEN_URL, data=payload, timeout=30, proxies=req_proxy)
    if resp.status_code != 200:
        print(f"[OAUTH] Gagal exchange: HTTP {resp.status_code} - {resp.text[:200]}")
        return None

    token_data = resp.json()
    print(f"[OAUTH] ✓ Token bundle diterima.")
    return token_data


def refresh_oauth_token(refresh_token: str, proxy_url: str = None):
    if proxy_url is None:
        proxy_url = pick_random_proxy()
    req_proxy = requests_proxy(proxy_url)
    print(f"[OAUTH] refresh proxy: {mask_proxy(proxy_url)}")

    payload = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": CLIENT_ID,
    }
    resp = requests.post(TOKEN_URL, data=payload, timeout=30, proxies=req_proxy)
    if resp.status_code != 200:
        print(f"[OAUTH] Refresh gagal: HTTP {resp.status_code}")
        return None
    return resp.json()