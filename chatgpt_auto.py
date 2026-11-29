"""
ChatGPT Auto Signup + Offer Checker (Playwright + Protocol)
============================================================
6 MODE:
  1. create       — Buat akun (retry dengan email sama kalau gagal transient)
  2. check        — Cek offer dari tokens.json
  3. token        — Refresh accessToken/idToken via browser
  4. export       — Sync token ke 9router.json
  5. oauth        — OAuth + phone verification (OTP Instan, reuse N akun)
  6. oauth-direct — OAuth tanpa phone verification

OAUTH TOKEN FLOW:
  - accessToken  ← chatgpt.com/api/auth/session
  - refreshToken ← auth.openai.com/oauth/token
  - idToken      ← auth.openai.com/oauth/token

OTP INSTAN (mode oauth):
  - OTPINSTAN_REUSE_COUNT=N → 1 nomor dipakai N akun
  - Setelah N slot terpakai → rotate ke nomor baru (cancel/finalize)
  - OTP lama di-skip → nunggu OTP baru tiap akun
  - Order tidak di-finish/cancel otomatis kecuali OTPINSTAN_CANCEL_AT_END=true

PROXY:
  - File: proxies.txt (format ip:port:user:pass, random per akun)
  - Toggle: PROXY_DISABLE=true di .env untuk bypass total
"""

import asyncio
import base64
import datetime as _dt
import hashlib
import json
import os
import random
import re
import secrets
import string
import sys
import urllib.parse
from datetime import datetime, timezone, timedelta

import requests
from faker import Faker
from playwright.async_api import async_playwright

from config import config
from logger import (
    log_generated_email,
    update_email_status,
    load_generated_emails,
)
from imap_checker import test_imap_connection, create_listener
from token_store import (
    load_tokens, upsert_token, delete_token, find_token,
    filter_tokens, stats as token_stats, is_expired,
    sync_all_exports,
)
from protocol_checker import (
    check_offer_protocol, check_offer_with_retry,
    print_protocol_results,
)
from token_refresher import (
    refresh_token_via_browser, refresh_all_tokens,
)
from offer_logger import log_offer_check
from otp_provider import OTPInstanClient
from smsbower_provider import SMSBowerMailClient
from proxy_helper import (
    load_proxies,
    pick_random_proxy,
    playwright_proxy,
    requests_proxy,
    mask_proxy,
    is_proxy_enabled,     # ← UBAH
)


fake = Faker()
OUTPUT_DIR = "output"
os.makedirs(OUTPUT_DIR, exist_ok=True)

_print_lock = asyncio.Lock()


async def ts_print(tag: str, msg: str):
    async with _print_lock:
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] [{tag}] {msg}")


# ============================================================
# PROXY HELPER
# ============================================================
def _pick_proxy_for_account() -> str | None:
    if not is_proxy_enabled():
        return None
    return pick_random_proxy(config.PROXY_FILE) or (config.PROXY or None)


def _proxy_summary() -> str:
    if not config.proxy_enabled():
        return "(disabled via PROXY_DISABLE)"
    n = len(load_proxies(config.PROXY_FILE))
    if n > 0:
        return f"{n} proxy dari {config.PROXY_FILE} (random per akun)"
    if config.PROXY:
        return f"fallback single proxy: {mask_proxy(config.PROXY)}"
    return "(direct — proxies.txt kosong)"


# ============================================================
# EXCEPTIONS
# ============================================================
ACCOUNT_DEACTIVATED_PATTERNS = [
    "do not have an account because it has been deleted",
    "has been deleted or deactivated",
    "account has been deleted",
    "account has been deactivated",
    "account is deactivated",
    "account has been suspended",
    "account has been disabled",
]


class AccountDeactivatedError(Exception):
    def __init__(self, email: str, detail: str = ""):
        self.email = email
        self.detail = detail
        super().__init__(f"Akun {email} deactivated/deleted: {detail}")


class PermanentSignupError(Exception):
    pass


class EmailAlreadyExistsError(PermanentSignupError):
    pass


async def _detect_account_deactivated(page, wait_ms: int = 4000) -> bool:
    try:
        await page.wait_for_function(
            """(patterns) => {
                const t = ((document.body && document.body.innerText) || '').toLowerCase();
                return patterns.some(p => t.includes(p));
            }""",
            arg=ACCOUNT_DEACTIVATED_PATTERNS,
            timeout=wait_ms,
        )
        return True
    except Exception:
        return False


# ============================================================
# GENERATOR DATA RANDOM
# ============================================================
def generate_email(domain: str) -> str:
    style = random.choice(["name", "name_num", "word_num", "random"])
    if style == "name":
        local = fake.first_name().lower() + "." + fake.last_name().lower()
    elif style == "name_num":
        local = fake.first_name().lower() + str(random.randint(10, 9999))
    elif style == "word_num":
        local = fake.word().lower() + str(random.randint(100, 99999))
    else:
        local = "".join(random.choices(string.ascii_lowercase + string.digits, k=10))
    local = re.sub(r"[^a-z0-9._]", "", local)
    return f"{local}@{domain}"


def generate_full_name() -> str:
    return f"{fake.first_name()} {fake.last_name()}"


def generate_age(min_age: int = 18, max_age: int = 45) -> str:
    return str(random.randint(min_age, max_age))


def generate_password() -> str:
    return "Str0ngPass!" + str(random.randint(100000, 999999))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ============================================================
# JWT HELPER
# ============================================================
def decode_jwt_payload(token: str) -> dict | None:
    if not token:
        return None
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload_b64 = parts[1]
        padding = "=" * (-len(payload_b64) % 4)
        return json.loads(base64.urlsafe_b64decode(payload_b64 + padding))
    except Exception:
        return None


def extract_email_from_id_token(id_token: str) -> str | None:
    payload = decode_jwt_payload(id_token)
    if not payload:
        return None
    return payload.get("email") or payload.get("preferred_username")


# ============================================================
# JS KONSTANTA
# ============================================================
JS_SET_VALUE = """
(el, value) => {
    const proto = el instanceof HTMLTextAreaElement
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, '');
    el.dispatchEvent(new Event('input', { bubbles: true }));
    setter.call(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
}
"""


# ============================================================
# PLAYWRIGHT HELPERS
# ============================================================
async def wait_and_fill(page, selector: str, text: str, timeout: int = None,
                         verify: bool = True) -> bool:
    timeout = timeout or config.DEFAULT_TIMEOUT
    locator = page.locator(selector).first
    await locator.wait_for(state="visible", timeout=timeout)

    try:
        await locator.click()
        await asyncio.sleep(0.2)
        await page.keyboard.press("Control+A")
        await page.keyboard.press("Backspace")
        await asyncio.sleep(0.1)
        for ch in text:
            await page.keyboard.type(ch, delay=50)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)
        current = await locator.input_value()
        if current == text:
            return True
        print(f"[WARN] S1 mismatch: '{current}'")
    except Exception as e:
        print(f"[WARN] S1 error: {e}")

    try:
        await locator.fill("")
        await locator.press_sequentially(text, delay=40)
        await asyncio.sleep(0.2)
        current = await locator.input_value()
        if current == text:
            return True
        print(f"[WARN] S2 mismatch: '{current}'")
    except Exception as e:
        print(f"[WARN] S2 error: {e}")

    try:
        await locator.evaluate(JS_SET_VALUE, text)
        await asyncio.sleep(0.2)
        current = await locator.input_value()
        if current == text:
            return True
        print(f"[WARN] S3 mismatch: '{current}'")
    except Exception as e:
        print(f"[WARN] S3 error: {e}")

    return False


async def fill_age_or_birthdate(page, age: str, timeout: int = None) -> bool:
    timeout = timeout or config.DEFAULT_TIMEOUT
    field_info = await page.evaluate("""() => {
        const el = document.querySelector('input[name="age"]')
            || document.querySelector('input[name="birthdate"]')
            || document.querySelector('input[name="birth_date"]')
            || document.querySelector('input[type="date"]');
        if (!el) return { found: false };
        return {
            found: true, name: el.name, type: el.type,
            min: el.min || null, max: el.max || null,
        };
    }""")
    print(f"[FORM] Age field info: {field_info}")
    if not field_info.get("found"):
        return False
    field_type = field_info.get("type", "number")
    field_name = field_info.get("name", "age")
    if field_type == "date":
        return await _fill_date_field(page, field_name, age, timeout)
    return await _fill_number_field(page, field_name, age, timeout)


async def _fill_number_field(page, field_name, age, timeout):
    selector = f'input[name="{field_name}"]'
    locator = page.locator(selector).first
    await locator.wait_for(state="visible", timeout=timeout)
    await locator.click()
    await asyncio.sleep(0.2)
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Backspace")
    await asyncio.sleep(0.1)
    for ch in age:
        await page.keyboard.type(ch, delay=100)
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.2)
    await page.keyboard.press("Tab")
    await asyncio.sleep(0.3)
    current = await locator.input_value()
    if current == age:
        return True
    await locator.click()
    await locator.evaluate(JS_SET_VALUE, age)
    await asyncio.sleep(0.3)
    current = await locator.input_value()
    return current == age


async def _fill_date_field(page, field_name, age, timeout):
    selector = f'input[name="{field_name}"]'
    locator = page.locator(selector).first
    await locator.wait_for(state="visible", timeout=timeout)
    current_year = _dt.datetime.now().year
    birth_year = current_year - int(age)
    birth_month = random.randint(1, 12)
    birth_day = random.randint(1, 28)
    birth_date = f"{birth_year:04d}-{birth_month:02d}-{birth_day:02d}"
    print(f"[FORM] Konversi age {age} → birth date {birth_date}")
    try:
        await locator.fill(birth_date)
        await asyncio.sleep(0.3)
        current = await locator.input_value()
        if current == birth_date:
            return True
    except Exception as e:
        print(f"[WARN] fill date error: {e}")
    try:
        await locator.click()
        await asyncio.sleep(0.2)
        await page.keyboard.press("Control+A")
        await page.keyboard.press("Backspace")
        for ch in f"{birth_month:02d}{birth_day:02d}{birth_year:04d}":
            await page.keyboard.type(ch, delay=80)
            await asyncio.sleep(0.03)
        await asyncio.sleep(0.3)
        current = await locator.input_value()
        if current:
            return True
    except Exception as e:
        print(f"[WARN] keyboard date error: {e}")
    await locator.evaluate(JS_SET_VALUE, birth_date)
    await asyncio.sleep(0.3)
    current = await locator.input_value()
    return bool(current)


async def click_submit_continue(page, timeout: int = None):
    timeout = timeout or config.DEFAULT_TIMEOUT
    locator = page.locator('button[type="submit"]:has-text("Continue")').first
    await locator.wait_for(state="visible", timeout=timeout)
    await locator.click()


async def debug_dump_inputs(page) -> list[dict]:
    return await page.evaluate("""() => {
        return [...document.querySelectorAll('input')].map(el => ({
            name: el.name || null, id: el.id || null, type: el.type,
            value: el.value, placeholder: el.placeholder || null,
            required: el.required,
            ariaInvalid: el.getAttribute('aria-invalid'),
            disabled: el.disabled,
        }));
    }""")


# ============================================================
# EKSTRAK SESSION
# ============================================================
async def extract_session(page) -> dict | None:
    try:
        await page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    last_error = None
    for attempt in range(1, 4):
        try:
            if "chatgpt.com" not in page.url:
                await page.goto(config.CHATGPT_URL, wait_until="networkidle")
                await asyncio.sleep(2)
            session = await page.evaluate("""async () => {
                try {
                    const r = await fetch('/api/auth/session', {
                        credentials: 'same-origin', cache: 'no-store'
                    });
                    return r.ok ? await r.json() : null;
                } catch (e) { return { _error: e.message }; }
            }""")
            if session and session.get("accessToken"):
                return session
            last_error = (session or {}).get("_error") or "Session tidak berisi accessToken"
            print(f"[SESSION] Percobaan {attempt}: {last_error}, tunggu 3s...")
            await asyncio.sleep(3)
        except Exception as e:
            last_error = str(e)
            print(f"[SESSION] Percobaan {attempt} error: {last_error}")
            await asyncio.sleep(3)
    return None


# ============================================================
# SMSBOWER
# ============================================================
async def _acquire_smsbower_email(client: SMSBowerMailClient) -> dict | None:
    print(f"[SMSBOWER] Request temp mail "
          f"(service={config.SMSBOWER_MAIL_SERVICE}, "
          f"domain={config.SMSBOWER_MAIL_DOMAIN})...")
    try:
        resp = await asyncio.to_thread(
            client.get_activation,
            config.SMSBOWER_MAIL_SERVICE,
            config.SMSBOWER_MAIL_DOMAIN,
            config.SMSBOWER_MAX_PRICE or None,
        )
    except Exception as e:
        print(f"[SMSBOWER] ✗ get_activation error: {e}")
        return None
    if resp.get("status") != 1:
        print(f"[SMSBOWER] ✗ {resp.get('error')}")
        return None
    email = resp.get("mail", "").strip()
    mail_id = resp.get("mailId")
    if not email or mail_id is None:
        print(f"[SMSBOWER] ✗ Response tidak lengkap: {resp}")
        return None
    print(f"[SMSBOWER] ✓ Email: {email} (mailId={mail_id})")
    return {"email": email, "mail_id": mail_id}


def _close_activation(client: SMSBowerMailClient, mail_id,
                       status: int = 3, tag: str = "SMSBOWER"):
    if not client or mail_id is None:
        return
    try:
        r = client.set_status(mail_id, status)
        if r.get("status") == 1:
            print(f"[{tag}] ✓ setStatus(mailId={mail_id}, status={status})")
        else:
            print(f"[{tag}] ⚠️ setStatus gagal: {r.get('error')}")
    except Exception as e:
        print(f"[{tag}] ⚠️ setStatus error: {e}")


def _reopen_activation(client: SMSBowerMailClient, mail_id,
                        tag: str = "SMSBOWER") -> bool:
    if not client or mail_id is None:
        return False
    try:
        r = client.set_status(mail_id, 5)
        if r.get("status") == 1:
            print(f"[{tag}] ✓ Reopen activation mailId={mail_id}")
            return True
        print(f"[{tag}] ⚠️ Reopen gagal: {r.get('error')}")
        return False
    except Exception as e:
        print(f"[{tag}] ⚠️ Reopen error: {e}")
        return False


# ============================================================
# ALUR SIGNUP
# ============================================================
async def signup_one_account(browser, email_addr, password, full_name, age,
                              thread_id, listener,
                              mail_id=None, smsbower_client=None,
                              proxy_url=None) -> dict:
    tag = f"T{thread_id}"

    ctx_kwargs = {
        "viewport": {"width": 1280, "height": 900},
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "locale": "en-US",
    }
    p_settings = playwright_proxy(proxy_url)
    if p_settings:
        ctx_kwargs["proxy"] = p_settings
        await ts_print(tag, f"proxy: {mask_proxy(proxy_url)}")
    else:
        await ts_print(tag, "proxy: (direct)")

    context = await browser.new_context(**ctx_kwargs)
    page = await context.new_page()
    safe_email = email_addr.replace("@", "_at_").replace(".", "_")
    update_email_status(email_addr, "signing_up")

    base_result = {
        "email": email_addr, "password": password,
        "full_name": full_name, "age": age,
        "mail_id": mail_id, "timestamp": now_iso(),
    }

    try:
        await ts_print(tag, f"Buka signup untuk {email_addr}")
        await page.goto(config.SIGNUP_URL, wait_until="networkidle")

        ok = await wait_and_fill(
            page, 'input[type="email"][name="username"]', email_addr
        )
        if not ok:
            raise RuntimeError("Email field gagal diisi")
        await click_submit_continue(page)

        if await _detect_account_deactivated(page, wait_ms=2000):
            raise AccountDeactivatedError(email_addr, "setelah email step")

        password_link_found = False
        try:
            link = page.locator('a:has-text("Continue with password")').first
            await link.wait_for(state="visible", timeout=15000)
            await link.click()
            password_link_found = True
            await ts_print(tag, "✓ Klik Continue with password")
        except Exception as e:
            await ts_print(tag, f"⚠️ Link password tidak muncul: {e}")

        if not password_link_found:
            try:
                pwd_field = page.locator('input[type="password"]').first
                await pwd_field.wait_for(state="visible", timeout=5000)
                raise EmailAlreadyExistsError(
                    f"Email {email_addr} sudah terdaftar di OpenAI"
                )
            except EmailAlreadyExistsError:
                raise
            except Exception:
                await ts_print(tag, "⚠️ Password field juga tidak muncul, lanjut coba")

        await ts_print(tag, "Isi password")
        ok = await wait_and_fill(
            page,
            'input[autocomplete="new-password"][name="new-password"]',
            password,
        )
        if not ok:
            raise RuntimeError("Password field gagal diisi")
        await click_submit_continue(page)

        await page.wait_for_selector(
            'input[autocomplete="one-time-code"][name="code"]',
            state="visible", timeout=config.DEFAULT_TIMEOUT,
        )

        await ts_print(tag, f"Ambil OTP untuk {email_addr}...")
        code = None
        if mail_id is not None and smsbower_client is not None:
            await ts_print(tag, f"Sumber OTP: SMSBower (mailId={mail_id})")
            try:
                code = await asyncio.to_thread(
                    smsbower_client.wait_for_code,
                    mail_id,
                    config.SMSBOWER_CODE_TIMEOUT,
                    config.SMSBOWER_CODE_INTERVAL,
                )
            except Exception as e:
                raise RuntimeError(f"SMSBower OTP error: {e}")
            if not code:
                raise RuntimeError("SMSBower OTP timeout / canceled")
        elif listener is not None:
            await ts_print(tag, "Sumber OTP: IMAP")
            try:
                code = await asyncio.to_thread(
                    listener.wait_for_otp, email_addr,
                    timeout=config.OTP_TIMEOUT,
                )
            except (asyncio.TimeoutError, TimeoutError) as e:
                raise RuntimeError(f"IMAP OTP timeout: {e}")
        else:
            raise RuntimeError("Tidak ada sumber OTP (SMSBower & IMAP)")

        await ts_print(tag, f"OTP: {code}")
        ok = await wait_and_fill(
            page, 'input[autocomplete="one-time-code"][name="code"]', code
        )
        if not ok:
            raise RuntimeError("OTP field gagal diisi")

        await page.locator(
            'button[type="submit"][name="intent"][value="validate"]'
        ).first.click()

        await page.wait_for_selector(
            'input[name="name"]', state="visible",
            timeout=config.DEFAULT_TIMEOUT,
        )
        await ts_print(tag, f"Isi nama: {full_name}")
        ok_name = await wait_and_fill(page, 'input[name="name"]', full_name)
        if not ok_name:
            raise RuntimeError("Full name field gagal diisi")
        await page.keyboard.press("Tab")
        await asyncio.sleep(0.5)

        await ts_print(tag, f"Isi umur: {age}")
        ok_age = await fill_age_or_birthdate(page, age)
        if not ok_age:
            inputs = await debug_dump_inputs(page)
            print(f"[DEBUG] Inputs: {json.dumps(inputs, indent=2)}")
            raise RuntimeError("Age/Birthdate field gagal diisi")

        name_val = await page.locator('input[name="name"]').first.input_value()
        age_el = page.locator(
            'input[name="age"], input[name="birthdate"], input[type="date"]'
        ).first
        age_val = await age_el.input_value()
        if not name_val or not age_val:
            raise RuntimeError(f"Form invalid: name='{name_val}', age='{age_val}'")

        await click_submit_continue(page)
        await ts_print(tag, "Signup selesai, tunggu navigasi...")
        try:
            await page.wait_for_load_state("networkidle", timeout=30000)
        except Exception:
            pass
        await asyncio.sleep(3)
        update_email_status(email_addr, "signed_up")

        await ts_print(tag, "Ekstrak session...")
        session = await extract_session(page)
        if not session:
            raise RuntimeError("Gagal ekstrak session")

        entry = upsert_token(email_addr, session)
        await ts_print(tag, f"✓ Token disimpan: {email_addr}")

        await ts_print(tag, "Cek offer...")
        try:
            offer = check_offer_protocol(
                entry["access_token"], proxy=proxy_url,
            )
        except Exception as e:
            offer = {"ok": False, "reason": f"Protocol error: {e}"}

        try:
            log_offer_check(email_addr, offer, source="auto")
        except Exception:
            pass

        if offer.get("ok"):
            update_email_status(
                email_addr, "checked_offer",
                extra={
                    "account_id": offer["account"]["account_id"],
                    "plan_type": offer["account"]["plan_type"],
                    "country": offer["account"]["country"],
                    "plus_state": offer["plus"]["state"],
                    "business_state": offer["business"]["state"],
                },
            )
            await ts_print(
                tag,
                f"✅ {email_addr} | Plus={offer['plus']['state']} | "
                f"Business={offer['business']['state']}"
            )
        else:
            update_email_status(
                email_addr, "offer_check_failed",
                extra={"offer_error": offer.get("reason")},
            )
            await ts_print(tag, f"⚠️ {email_addr} | {offer.get('reason')}")

        return {
            **base_result,
            "offer": offer,
            "_success": True,
            "_retryable": False,
            "_reason": None,
        }

    except AccountDeactivatedError as e:
        await ts_print(tag, f"❌ {e}")
        await ts_print(tag, f"→ Hapus semua creds untuk {email_addr}")
        _cleanup_account_creds_sync(email_addr)
        update_email_status(email_addr, "deactivated", extra={"error": str(e)})
        return {
            **base_result,
            "offer": {"ok": False, "reason": str(e)},
            "_success": False, "_retryable": False,
            "_reason": "deactivated",
        }

    except EmailAlreadyExistsError as e:
        await ts_print(tag, f"❌ {e}")
        await ts_print(tag, f"→ Akun sudah terdaftar, tidak bisa signup ulang")
        await ts_print(tag, f"→ Hint: pakai mode 'oauth-direct' atau 'token'")
        update_email_status(
            email_addr, "email_exists", extra={"error": str(e)}
        )
        return {
            **base_result,
            "offer": {"ok": False, "reason": str(e)},
            "_success": False, "_retryable": False,
            "_reason": "email_exists",
        }

    except PermanentSignupError as e:
        await ts_print(tag, f"❌ Permanent error: {e}")
        update_email_status(email_addr, "failed",
                            extra={"error": str(e), "permanent": True})
        return {
            **base_result,
            "offer": {"ok": False, "reason": str(e)},
            "_success": False, "_retryable": False,
            "_reason": str(e),
        }

    except asyncio.CancelledError:
        await ts_print(tag, f"⏹️ Dibatalkan: {email_addr}")
        update_email_status(email_addr, "cancelled")
        raise

    except Exception as e:
        await ts_print(tag, f"❌ ERROR signup {email_addr}: {e}")
        update_email_status(email_addr, "failed", extra={"error": str(e)})
        try:
            await page.screenshot(
                path=os.path.join(OUTPUT_DIR, f"error_{safe_email}.png")
            )
        except Exception:
            pass
        return {
            **base_result,
            "offer": {"ok": False, "reason": str(e)},
            "_success": False, "_retryable": True,
            "_reason": str(e),
        }
    finally:
        try:
            await context.close()
        except Exception:
            pass


# ============================================================
# TASK WRAPPER
# ============================================================
async def create_account_task(semaphore, browser, thread_id, account_index,
                                delay_start, listener, smsbower_client=None) -> dict:
    tag = f"T{thread_id}"
    if delay_start > 0:
        await ts_print(tag, f"Delay awal {delay_start}s")
        try:
            await asyncio.sleep(delay_start)
        except asyncio.CancelledError:
            raise

    async with semaphore:
        await ts_print(tag, f"Mulai akun #{account_index}")

        proxy_url = _pick_proxy_for_account()
        await ts_print(tag, f"proxy: {mask_proxy(proxy_url)}")

        email_addr = None
        mail_id = None
        provider = "local"

        if smsbower_client is not None:
            got = await _acquire_smsbower_email(smsbower_client)
            if got:
                email_addr = got["email"]
                mail_id = got["mail_id"]
                provider = "smsbower"

        if email_addr is None:
            email_addr = generate_email(config.EMAIL_DOMAIN)
            provider = "local"

        full_name = generate_full_name()
        age = generate_age()
        password = generate_password()

        log_generated_email(
            email_addr, password, full_name, age,
            status="generated", mail_id=mail_id, provider=provider,
        )
        await ts_print(tag, f"Email: {email_addr} (provider={provider})")

        max_attempts = max(1, config.CREATE_MAX_ATTEMPTS)
        result = None
        attempt = 0

        try:
            while attempt < max_attempts:
                attempt += 1
                tag_attempt = f"T{thread_id}#{attempt}"

                if attempt > 1:
                    if mail_id is not None and smsbower_client is not None:
                        await ts_print(tag_attempt,
                                       f"Reopen activation mailId={mail_id}")
                        _reopen_activation(smsbower_client, mail_id, tag=tag_attempt)
                        await asyncio.sleep(2)

                    await ts_print(
                        tag_attempt,
                        f"Retry attempt {attempt}/{max_attempts} "
                        f"untuk {email_addr} — delay {config.CREATE_RETRY_DELAY}s",
                    )
                    await asyncio.sleep(config.CREATE_RETRY_DELAY)

                await ts_print(tag_attempt,
                               f"Attempt {attempt}/{max_attempts} mulai")

                try:
                    result = await asyncio.wait_for(
                        signup_one_account(
                            browser, email_addr, password, full_name, age,
                            thread_id, listener,
                            mail_id=mail_id, smsbower_client=smsbower_client,
                            proxy_url=proxy_url,
                        ),
                        timeout=config.TASK_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    await ts_print(
                        tag_attempt,
                        f"⏱️ Timeout {config.TASK_TIMEOUT}s",
                    )
                    result = {
                        "email": email_addr, "password": password,
                        "full_name": full_name, "age": age,
                        "mail_id": mail_id, "timestamp": now_iso(),
                        "offer": {"ok": False,
                                  "reason": f"Timeout {config.TASK_TIMEOUT}s"},
                        "_success": False, "_retryable": True,
                        "_reason": "timeout",
                    }
                    update_email_status(
                        email_addr, "failed",
                        extra={"error": "timeout", "attempt": attempt},
                    )

                if result.get("_success"):
                    await ts_print(tag_attempt,
                                   f"✓ Sukses attempt {attempt}")
                    break

                if not result.get("_retryable", True):
                    await ts_print(
                        tag_attempt,
                        f"✗ Permanent fail ({result.get('_reason')}), stop retry",
                    )
                    break

                if attempt < max_attempts:
                    await ts_print(
                        tag_attempt,
                        f"✗ Attempt {attempt} gagal "
                        f"({result.get('_reason')}), retry...",
                    )
                else:
                    await ts_print(
                        tag_attempt,
                        f"✗ Max attempts ({max_attempts}) tercapai, stop",
                    )

        except asyncio.CancelledError:
            if mail_id is not None and smsbower_client is not None:
                _close_activation(smsbower_client, mail_id, status=2)
            raise

        if mail_id is not None and smsbower_client is not None:
            if result and result.get("_success"):
                status = 5 if config.SMSBOWER_KEEP_OPEN else 3
                _close_activation(smsbower_client, mail_id, status=status)
            else:
                _close_activation(smsbower_client, mail_id, status=2)

        if result:
            result.pop("_success", None)
            result.pop("_retryable", None)
            result.pop("_reason", None)
            result["attempts"] = attempt

        result["thread_id"] = thread_id
        result["account_index"] = account_index
        result["proxy"] = mask_proxy(proxy_url)
        return result


# ============================================================
# MODE 1: CREATE
# ============================================================
def _make_smsbower_client() -> SMSBowerMailClient | None:
    if not config.smsbower_enabled():
        return None
    print(f"[SMSBOWER] Client siap (service={config.SMSBOWER_MAIL_SERVICE}, "
          f"domain={config.SMSBOWER_MAIL_DOMAIN})")
    return SMSBowerMailClient(config.SMSBOWER_API_KEY)


async def run_create_mode(account_count: int = None):
    account_count = account_count or config.ACCOUNT_COUNT
    max_threads = min(config.MAX_THREADS, account_count)

    print("=" * 60)
    print("MODE: CREATE ACCOUNT")
    print(f"Jumlah akun   : {account_count}")
    print(f"Max threads   : {max_threads}")
    print(f"Create retry  : {config.CREATE_MAX_ATTEMPTS} attempts "
          f"(delay {config.CREATE_RETRY_DELAY}s)")
    print(f"Email source  : "
          f"{'SMSBower (' + config.SMSBOWER_MAIL_DOMAIN + ')' if config.smsbower_enabled() else 'Local + IMAP'}")
    print(f"Proxy         : {_proxy_summary()}")
    print("=" * 60)

    smsbower_client = _make_smsbower_client()

    if config.IMAP_CHECK and not config.smsbower_enabled():
        print("\n[PRE-FLIGHT] Test koneksi Gmail IMAP...")
        imap_result = test_imap_connection(
            imap_server=config.IMAP_SERVER, imap_port=config.IMAP_PORT,
            email_addr=config.IMAP_USER, password=config.IMAP_PASSWORD,
            folder=config.IMAP_FOLDER, timeout=config.IMAP_TIMEOUT,
        )
        if not imap_result.ok:
            print(f"\n[✗] IMAP check gagal: {imap_result.error}")
            if config.IMAP_FAIL_FAST:
                return
        else:
            print("[✓] IMAP OK\n")

    listener = None
    if not config.smsbower_enabled() or config.IMAP_USER:
        print(f"[IMAP-LISTEN] Nyalakan listener (folders={config.IMAP_FOLDERS})...")
        listener = create_listener(
            imap_server=config.IMAP_SERVER, imap_port=config.IMAP_PORT,
            imap_user=config.IMAP_USER, imap_password=config.IMAP_PASSWORD,
            folders=config.IMAP_FOLDERS,
            poll_interval=config.IMAP_POLL_INTERVAL,
        )

        def on_otp(email, code):
            print(f"[LISTENER] OTP masuk: {email} → {code}")

        try:
            baseline = listener.start(on_otp=on_otp)
            print(f"[IMAP-LISTEN] ✓ Aktif (baseline: {baseline})\n")
        except Exception as e:
            print(f"[✗] Gagal start listener: {e}")
            listener = None

    all_results = []
    start_time = datetime.now()
    tasks = []
    cancelled = False

    async with async_playwright() as p:
        launch_kwargs = {
            "headless": config.HEADLESS,
            "args": [
                "--no-sandbox", "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
            ],
        }
        if config.BROWSER_CHANNEL and config.BROWSER_CHANNEL.lower() != "chromium":
            launch_kwargs["channel"] = config.BROWSER_CHANNEL

        print(f"[BROWSER] Launch {config.BROWSER_CHANNEL}...")
        browser = await p.chromium.launch(**launch_kwargs)

        try:
            semaphore = asyncio.Semaphore(max_threads)
            for i in range(account_count):
                tasks.append(asyncio.create_task(
                    create_account_task(
                        semaphore, browser, i + 1, i + 1,
                        (i % max_threads) * config.THREAD_DELAY,
                        listener, smsbower_client=smsbower_client,
                    )
                ))
            print(f"\n[CONCURRENT] {account_count} task / {max_threads} thread...\n")
            try:
                results = await asyncio.gather(*tasks, return_exceptions=True)
            except asyncio.CancelledError:
                cancelled = True
                results = []
        except KeyboardInterrupt:
            cancelled = True
            print("\n[!] Ctrl+C diterima...")
            for t in tasks:
                t.cancel()
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            except Exception:
                pass
            results = []
        finally:
            try:
                await browser.close()
            except Exception:
                pass

    if listener:
        listener.stop()

    if not cancelled and tasks:
        for r in results:
            if isinstance(r, Exception):
                all_results.append({
                    "email": "?", "password": "?", "full_name": "?", "age": "?",
                    "offer": {"ok": False, "reason": str(r)},
                    "timestamp": now_iso(),
                })
            elif r is not None:
                all_results.append(r)

    if all_results:
        save_results(all_results)

    elapsed = (datetime.now() - start_time).total_seconds()
    print("\n" + "=" * 60)
    print(f"RINGKASAN CREATE ({'DIBATALKAN' if cancelled else 'SELESAI'}, {elapsed:.1f}s)")
    print("=" * 60)
    if not all_results:
        print("(tidak ada hasil)")
        return
    success = 0
    for r in all_results:
        offer = r.get("offer") or {}
        attempts = r.get("attempts", 1)
        attempts_str = f" (attempt {attempts})" if attempts > 1 else ""
        if offer.get("ok"):
            print(f"{r['email']:40} Plus={offer['plus']['state']:12} "
                  f"Business={offer['business']['state']}{attempts_str}")
            success += 1
        else:
            print(f"{r['email']:40} ERROR: {offer.get('reason', '?')[:50]}"
                  f"{attempts_str}")
    print("=" * 60)
    print(f"Sukses: {success}/{len(all_results)}")
    print("=" * 60)


def save_results(results: list[dict]) -> str:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(OUTPUT_DIR, f"create_results_{ts}.json")
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        print(f"[✓] Hasil: {path}")
    except Exception as e:
        print(f"[WARN] Gagal save results: {e}")
    return path


# ============================================================
# MODE 2: CHECK
# ============================================================
async def run_check_mode(filter_word: str = "", include_expired: bool = False):
    tokens = filter_tokens(filter_word, include_expired=include_expired)
    if not tokens:
        print(f"✗ Tidak ada token valid (filter='{filter_word}')")
        return

    max_threads = min(config.MAX_THREADS, len(tokens))
    print("=" * 60)
    print("MODE: CHECK ACCOUNT")
    print(f"Jumlah token  : {len(tokens)}")
    print(f"Max threads   : {max_threads}")
    print(f"Proxy         : {_proxy_summary()}")
    print("=" * 60)

    semaphore = asyncio.Semaphore(max_threads)
    start_time = datetime.now()

    async def check_one(token, thread_id, delay):
        if delay > 0:
            await asyncio.sleep(delay)
        async with semaphore:
            email = token.get("email", "?")
            proxy_url = _pick_proxy_for_account()
            await ts_print(f"T{thread_id}",
                           f"Cek {email} (proxy={mask_proxy(proxy_url)})")
            try:
                result = check_offer_protocol(
                    token["access_token"], proxy=proxy_url,
                )
            except Exception as e:
                result = {"ok": False, "reason": str(e)}
            result["email"] = email
            if result.get("ok"):
                try:
                    log_offer_check(email, result, source="batch")
                except Exception:
                    pass
                await ts_print(
                    f"T{thread_id}",
                    f"✅ {email} | Plus={result['plus']['state']} | "
                    f"Business={result['business']['state']}",
                )
            else:
                await ts_print(f"T{thread_id}",
                               f"⚠️ {email} | {result.get('reason')}")
            return result

    tasks = []
    for i, t in enumerate(tokens):
        tasks.append(asyncio.create_task(
            check_one(t, i + 1, (i % max_threads) * config.THREAD_DELAY)
        ))
    print(f"\n[CONCURRENT] {len(tokens)} cek dengan {max_threads} thread...\n")
    try:
        results = await asyncio.gather(*tasks, return_exceptions=True)
    except KeyboardInterrupt:
        for t in tasks:
            t.cancel()
        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        except Exception:
            pass
        results = []

    clean = [r for r in results if r is not None and not isinstance(r, Exception)]
    elapsed = (datetime.now() - start_time).total_seconds()
    print("\n" + "=" * 60)
    print(f"RINGKASAN CHECK ({elapsed:.1f}s)")
    print("=" * 60)
    print_protocol_results(clean)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(OUTPUT_DIR, f"check_results_{ts}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2, ensure_ascii=False)
    print(f"[✓] Hasil: {path}")


# ============================================================
# MODE 3: TOKEN
# ============================================================
async def run_token_mode(filter_word: str = ""):
    print("=" * 60)
    print("MODE: TOKEN REFRESH")
    print(f"Filter        : {filter_word or '(semua)'}")
    print(f"Proxy         : {_proxy_summary()}")
    print("=" * 60)
    result = await refresh_all_tokens(filter_word)
    print("\n" + "=" * 60)
    print("RINGKASAN TOKEN REFRESH")
    print("=" * 60)
    print(f"Refreshed : {result['refreshed']}")
    print(f"Failed    : {result['failed']}")
    print(f"Skipped   : {result['skipped']}")
    st = token_stats()
    print(f"\ntokens.json: {st['total']} total "
          f"({st['valid']} valid, {st['expired']} expired)")
    print("=" * 60)


# ============================================================
# MODE 4: EXPORT
# ============================================================
def run_export_mode():
    print("=" * 60)
    print("MODE: EXPORT TOKEN → 9router.json")
    print("=" * 60)
    result = sync_all_exports()
    print(f"\nTokens total    : {result['tokens_total']}")
    print(f"9router count   : {result['9router_count']}")
    print(f"9router path    : {result['9router_path']}")
    print("=" * 60)


# ============================================================
# OAUTH constants
# ============================================================
OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
OAUTH_AUTH_URL = "https://auth.openai.com/oauth/authorize"
OAUTH_TOKEN_URL = "https://auth.openai.com/oauth/token"
OAUTH_REDIRECT_URI = "http://localhost:1455/auth/callback"
OAUTH_SCOPE = "openid profile email offline_access"


def _generate_pkce():
    cv = base64.urlsafe_b64encode(
        secrets.token_bytes(32)
    ).rstrip(b'=').decode('utf-8')
    cc = base64.urlsafe_b64encode(
        hashlib.sha256(cv.encode('utf-8')).digest()
    ).rstrip(b'=').decode('utf-8')
    return cv, cc


def _build_auth_url(code_challenge: str, state: str) -> str:
    params = {
        "client_id": OAUTH_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": OAUTH_REDIRECT_URI,
        "scope": OAUTH_SCOPE,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return f"{OAUTH_AUTH_URL}?{urllib.parse.urlencode(params)}"


def _parse_callback_url(url: str) -> dict:
    out = {"code": None, "state": None, "error": None}
    try:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        if "code" in qs:
            out["code"] = qs["code"][0]
        if "state" in qs:
            out["state"] = qs["state"][0]
        if "error" in qs:
            out["error"] = qs["error"][0]
            if "error_description" in qs:
                out["error"] += ": " + qs["error_description"][0]
    except Exception as e:
        print(f"[OAUTH] parse callback error: {e}")
    return out


async def _exchange_code_for_tokens(code: str, code_verifier: str,
                                     email: str,
                                     proxy_url=None) -> dict | None:
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": OAUTH_CLIENT_ID,
        "redirect_uri": OAUTH_REDIRECT_URI,
        "code_verifier": code_verifier,
    }
    proxies = requests_proxy(proxy_url)
    print(f"[OAUTH] Exchange code untuk {email}... proxy={mask_proxy(proxy_url)}")
    try:
        r = await asyncio.to_thread(
            requests.post, OAUTH_TOKEN_URL, data=payload,
            timeout=30, proxies=proxies,
        )
    except Exception as e:
        print(f"[OAUTH] ✗ POST error: {e}")
        return None
    if r.status_code != 200:
        print(f"[OAUTH] ✗ HTTP {r.status_code}: {r.text[:200]}")
        return None
    try:
        data = r.json()
    except Exception as e:
        print(f"[OAUTH] ✗ JSON error: {e}")
        return None

    access = data.get("access_token")
    refresh = data.get("refresh_token")
    id_tok = data.get("id_token")
    expires_in = int(data.get("expires_in") or 3600)

    if not access:
        print(f"[OAUTH] ✗ No access_token: keys={list(data.keys())}")
        return None

    expires_at = (
        datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    ).isoformat()

    resolved_email = email
    if id_tok:
        decoded = decode_jwt_payload(id_tok)
        if decoded and decoded.get("email"):
            resolved_email = decoded["email"]

    print(f"[OAUTH] ✓ OAuth token diterima: "
          f"access={access[:25]}... "
          f"refresh={(refresh or '')[:25]}... "
          f"expires_in={expires_in}s")
    return {
        "accessToken": access,
        "refreshToken": refresh or "",
        "idToken": id_tok or "",
        "expires": expires_at,
        "user": {"email": resolved_email},
        "account": {},
        "statsigContext": {},
    }


async def _fetch_chatgpt_session(page, retries: int = 2) -> dict | None:
    for attempt in range(retries):
        try:
            print(f"[OAUTH] Navigate ke chatgpt.com (attempt {attempt+1}/{retries})...")
            await page.goto(
                "https://chatgpt.com/",
                wait_until="domcontentloaded",
                timeout=30000,
            )
            await asyncio.sleep(2 + attempt)
            if "/auth/" in page.url or "/login" in page.url:
                print(f"[OAUTH] ⚠️ Redirect ke login page ({page.url[:80]})")
                continue
            session = await page.evaluate("""async () => {
                try {
                    const r = await fetch('/api/auth/session', {
                        credentials: 'same-origin', cache: 'no-store'
                    });
                    return r.ok ? await r.json() : null;
                } catch (e) { return { _error: e.message }; }
            }""")
            if session and session.get("accessToken"):
                print(f"[OAUTH] ✓ Session chatgpt.com OK")
                return session
            err = (session or {}).get("_error") or "no accessToken"
            print(f"[OAUTH] ⚠️ Session kosong (attempt {attempt+1}): {err}")
        except Exception as e:
            print(f"[OAUTH] session fetch error (attempt {attempt+1}): {e}")
    return None


# ---------- cleanup ----------
def _cleanup_account_creds_sync(email: str) -> bool:
    safe_email = email.replace("@", "_at_").replace(".", "_")
    removed_any = False
    try:
        if delete_token(email):
            print(f"[CLEANUP] ✓ delete_token({email})")
            removed_any = True
    except Exception as e:
        print(f"[CLEANUP] ⚠️ delete_token error: {e}")
    for name in (
        f"router_storage_{safe_email}.json",
        f"creds_{safe_email}.json",
        f"session_{safe_email}.json",
        f"{safe_email}.json",
        f"{email}.json",
    ):
        path = os.path.join(OUTPUT_DIR, name)
        try:
            if os.path.exists(path):
                os.remove(path)
                print(f"[CLEANUP] ✓ hapus {name}")
                removed_any = True
        except Exception as e:
            print(f"[CLEANUP] ⚠️ gagal hapus {name}: {e}")
    return removed_any


async def delete_account_creds(email: str) -> bool:
    return _cleanup_account_creds_sync(email)


def _make_otpinstan_client() -> OTPInstanClient | None:
    if not config.otpinstan_enabled():
        print("[OTPINSTAN] ⚠️ API key / service_id kosong → pakai dummy")
        return None
    print(f"[OTPINSTAN] Client siap: server={config.OTPINSTAN_SERVER}, "
          f"service_id={config.OTPINSTAN_SERVICE_ID}, "
          f"reuse={config.OTPINSTAN_REUSE_COUNT}")
    return OTPInstanClient(config.OTPINSTAN_API_KEY, config.OTPINSTAN_SERVER)


def _cancel_otpinstan_safe(client, order_id: str):
    if not client or not order_id:
        return
    try:
        resp = client.cancel(order_id)
        if resp.get("success"):
            print(f"[OTPINSTAN] ✓ Cancel {order_id} "
                  f"(refund Rp {resp.get('refunded')})")
        else:
            print(f"[OTPINSTAN] ℹ️ Cancel {order_id} ditolak: "
                  f"{resp.get('error_code') or resp.get('message')}")
    except Exception as e:
        print(f"[OTPINSTAN] ⚠️ Cancel error: {e}")


def _finalize_order(client, order_id, used_count, tag="OTPINSTAN"):
    """
    Selesaikan order setelah slot OTP penuh (reuse count reached).
    - used=0 → cancel (refund aman)
    - used>0 → coba cancel; kalau ditolak (sudah terpakai), biarkan auto-timeout
    """
    if not client or not order_id:
        return
    print(f"[{tag}] Finalize order {order_id} (slot terpakai: {used_count}x)...")
    try:
        resp = client.cancel(order_id)
        if resp.get("success"):
            print(f"[{tag}] ✓ Cancel OK (refund Rp {resp.get('refunded')})")
        else:
            err = resp.get("error_code") or resp.get("message") or "unknown"
            if used_count == 0:
                print(f"[{tag}] ⚠️ Cancel ditolak: {err}")
            else:
                print(f"[{tag}] ℹ️ Cancel ditolak (sudah terpakai): {err}")
                print(f"[{tag}]    Order akan auto-timeout/finish di server")
    except Exception as e:
        print(f"[{tag}] ⚠️ Finalize error: {e}")


# ============================================================
# PHONE
# ============================================================
async def _select_country_indonesia(page) -> bool:
    btn = None
    try:
        btn = page.locator('button[aria-haspopup="listbox"]').first
        current = (await btn.text_content() or "").strip()
        if "Indonesia" in current:
            print("[PHONE] Country sudah Indonesia, skip")
            return True
        print(f"[PHONE] Country saat ini: {current!r}")
    except Exception as e:
        print(f"[PHONE] Cek current country gagal: {e}")

    try:
        result = await page.evaluate("""() => {
            for (const s of document.querySelectorAll('select')) {
                for (const o of s.options) {
                    const t = (o.textContent || '').toLowerCase();
                    if (t.includes('indonesia')) {
                        s.value = o.value;
                        s.dispatchEvent(new Event('input', {bubbles: true}));
                        s.dispatchEvent(new Event('change', {bubbles: true}));
                        return {value: o.value, text: o.textContent.trim()};
                    }
                }
            }
            return null;
        }""")
        if result:
            await asyncio.sleep(0.6)
            if btn:
                current = (await btn.text_content() or "").strip()
                if "Indonesia" in current:
                    print(f"[PHONE] ✓ Native select OK")
                    return True
            else:
                return True
    except Exception as e:
        print(f"[PHONE] Native select gagal: {e}")

    if btn is None:
        try:
            btn = page.locator('button[aria-haspopup="listbox"]').first
            await btn.wait_for(state="visible", timeout=3000)
        except Exception:
            return False

    try:
        await btn.click()
        await asyncio.sleep(0.8)
        search_input = None
        for sel in (
            '[role="listbox"] input[type="text"]',
            '[role="listbox"] input[type="search"]',
            '[role="dialog"] input[type="text"]',
            'input[placeholder*="search" i]',
            'input[placeholder*="country" i]',
        ):
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    try:
                        await loc.wait_for(state="visible", timeout=1500)
                        search_input = loc
                        break
                    except Exception:
                        continue
            except Exception:
                continue
        if search_input:
            try:
                await search_input.fill("")
            except Exception:
                pass
            await search_input.press_sequentially("Indonesia", delay=50)
            await asyncio.sleep(0.8)
        else:
            try:
                await page.keyboard.type("Indonesia", delay=60)
            except Exception:
                pass
            await asyncio.sleep(0.8)
        clicked = False
        for sel in (
            '[role="option"]:has-text("Indonesia")',
            'li[role="option"]:has-text("Indonesia")',
            '[role="option"][data-value="ID"]',
            '[data-key="ID"][role="option"]',
        ):
            try:
                loc = page.locator(sel).first
                if await loc.count() == 0:
                    continue
                try:
                    await loc.wait_for(state="visible", timeout=2000)
                except Exception:
                    continue
                try:
                    await loc.scroll_into_view_if_needed(timeout=2000)
                except Exception:
                    pass
                await loc.click()
                await asyncio.sleep(0.6)
                clicked = True
                break
            except Exception:
                continue
        if not clicked:
            try:
                await page.keyboard.press("Enter")
                await asyncio.sleep(0.5)
            except Exception:
                pass
        current = (await btn.text_content() or "").strip()
        if "Indonesia" in current:
            print(f"[PHONE] ✓ Country sekarang: {current}")
            return True
        print(f"[PHONE] Setelah type-ahead: {current!r}")
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
    except Exception as e:
        print(f"[PHONE] Type-ahead gagal: {e}")
    return False


async def _select_send_code_via_whatsapp(page) -> bool:
    wa_label = None
    for sel in (
        '[role="radiogroup"][aria-label*="Send code" i] '
        'label:has(input[type="radio"][value="whatsapp"])',
        '[role="radiogroup"] label:has(input[type="radio"][value="whatsapp"])',
        'label:has(input[type="radio"][value="whatsapp"])',
        'label:has-text("WhatsApp")',
    ):
        try:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                wa_label = loc
                break
        except Exception:
            continue
    if wa_label is None:
        print("[PHONE] ⚠️ Radio WhatsApp tidak ditemukan")
        return False
    try:
        state = await wa_label.get_attribute("data-state")
        if state == "on":
            print("[PHONE] WhatsApp sudah terpilih, skip")
            return True
    except Exception:
        pass
    try:
        await wa_label.wait_for(state="visible", timeout=5000)
        await wa_label.click()
        await asyncio.sleep(0.7)
        if (await wa_label.get_attribute("data-state")) == "on":
            print("[PHONE] ✓ WhatsApp terpilih (klik label)")
            return True
    except Exception as e:
        print(f"[PHONE] ⚠️ Klik label gagal: {e}")
    try:
        inp = page.locator('input[type="radio"][value="whatsapp"]').first
        if await inp.count() > 0:
            await inp.click(force=True)
            await asyncio.sleep(0.7)
            if (await wa_label.get_attribute("data-state")) == "on":
                print("[PHONE] ✓ WhatsApp terpilih (force input)")
                return True
    except Exception as e:
        print(f"[PHONE] ⚠️ Force input gagal: {e}")
    try:
        await page.evaluate("""() => {
            const inputs = document.querySelectorAll(
                'input[type="radio"][value="whatsapp"]'
            );
            for (const i of inputs) {
                i.click();
                i.checked = true;
                i.dispatchEvent(new Event('change', {bubbles: true}));
                i.dispatchEvent(new Event('input', {bubbles: true}));
            }
        }""")
        await asyncio.sleep(0.7)
        if (await wa_label.get_attribute("data-state")) == "on":
            print("[PHONE] ✓ WhatsApp terpilih (JS dispatch)")
            return True
    except Exception as e:
        print(f"[PHONE] ⚠️ JS dispatch gagal: {e}")
    print("[PHONE] ✗ Gagal pilih WhatsApp")
    return False


def _normalize_id_phone(raw: str) -> str:
    p = (raw or "").strip()
    if p.startswith("+"):
        p = p[1:]
    if p.startswith("62"):
        p = p[2:]
    elif p.startswith("0"):
        p = p[1:]
    return p


async def handle_phone_verification(page, otpinstan_client=None,
                                     reuse_order=None,
                                     wait_ms: int = 4000) -> dict | None:
    """
    Handle halaman phone verification.

    Kalau reuse_order di-set: {"order_id": "...", "phone": "812..."}
      → pakai order + nomor yang sudah ada (tidak buat order baru)
    """
    try:
        await page.wait_for_selector(
            '#tel, input[autocomplete="tel"]', timeout=wait_ms,
        )
    except Exception:
        return None

    print("[PHONE] ⚠️ Halaman verifikasi telepon terdeteksi")

    order_id = None
    phone_number = None
    provider = None

    if reuse_order:
        order_id = reuse_order["order_id"]
        phone_number = reuse_order["phone"]
        provider = "otpinstan-reuse"
        print(f"[PHONE] ♻️ Reuse nomor +62{phone_number} "
              f"(order={order_id})")
    elif otpinstan_client is not None:
        print(f"[PHONE] Order nomor OTP Instan "
              f"(service_id={config.OTPINSTAN_SERVICE_ID})...")
        try:
            order = await asyncio.to_thread(
                otpinstan_client.order,
                config.OTPINSTAN_SERVICE_ID,
                None,
                config.OTPINSTAN_MAX_PRICE if config.OTPINSTAN_MAX_PRICE > 0 else None,
            )
        except Exception as e:
            print(f"[PHONE] ✗ OTP Instan error: {e}")
            return {"ok": False, "order_id": None, "phone": "",
                    "provider": "otpinstan", "reason": str(e)}
        if not order.get("success"):
            print(f"[PHONE] ✗ OTP Instan gagal: {order.get('message')}")
            return {"ok": False, "order_id": None, "phone": "",
                    "provider": "otpinstan", "reason": order.get("message")}
        order_id = order.get("order_id")
        phone_number = _normalize_id_phone(order.get("phone", ""))
        provider = "otpinstan"
        print(f"[PHONE] ✓ Nomor BARU: +62{phone_number} "
              f"(order={order_id}, Rp {order.get('price')})")
    else:
        phone_number = "81234567890"
        provider = "dummy"
        print(f"[PHONE] ℹ️ Pakai nomor dummy: {phone_number}")

    await _select_country_indonesia(page)

    try:
        tel = page.locator('#tel, input[autocomplete="tel"]').first
        await tel.wait_for(state="visible", timeout=5000)
        await tel.click()
        await tel.fill("")
        await tel.press_sequentially(phone_number, delay=60)
        await asyncio.sleep(0.5)
        print(f"[PHONE] ✓ Phone diisi: {phone_number}")
    except Exception as e:
        print(f"[PHONE] ⚠️ Gagal isi phone: {e}")
        return {"ok": False, "order_id": order_id, "phone": phone_number,
                "provider": provider, "reason": str(e)}

    await _select_send_code_via_whatsapp(page)

    try:
        btn = page.locator(
            'button[type="submit"]:has-text("Continue"), '
            'button[type="submit"]:has-text("Send code"), '
            'button[type="submit"]:has-text("Next"), '
            'button[type="submit"]'
        ).first
        await btn.wait_for(state="visible", timeout=5000)
        await btn.click()
        await asyncio.sleep(3)
        print("[PHONE] ✓ Submit phone")
    except Exception as e:
        print(f"[PHONE] ⚠️ Submit tidak diklik: {e}")

    return {"ok": True, "order_id": order_id, "phone": phone_number,
            "provider": provider}


# ============================================================
# OAUTH LOGIN FLOW
# ============================================================
async def _check_phone_page_quick(page, wait_ms: int = 2000) -> bool:
    try:
        await page.wait_for_selector(
            '#tel, input[autocomplete="tel"]', timeout=wait_ms,
        )
        return True
    except Exception:
        return False


async def do_oauth_login_flow(page, email, password, listener,
                               otpinstan_client=None, smsbower_client=None,
                               mail_id=None, state=None,
                               skip_phone=False,
                               shared_ctx=None):
    if state is None:
        state = {}
    if shared_ctx is None:
        shared_ctx = {}

    if await _detect_account_deactivated(page, wait_ms=1500):
        raise AccountDeactivatedError(email, "halaman awal OAuth")

    # 1. Email
    try:
        email_input = page.locator(
            'input[type="email"], input[name="email"], '
            'input[name="username"], input[autocomplete="email"]'
        ).first
        await email_input.wait_for(state="visible", timeout=15000)
        await email_input.click()
        await email_input.fill("")
        await email_input.press_sequentially(email, delay=50)
        await asyncio.sleep(0.5)
        print(f"[OAUTH] ✓ Email diisi: {email}")
    except Exception as e:
        print(f"[OAUTH] ⚠️ Email input tidak ditemukan: {e}")

    # 2. Continue
    try:
        btn = page.locator(
            'button[type="submit"]:has-text("Continue"), '
            'button[type="submit"]:has-text("Next"), '
            'button:has-text("Continue")'
        ).first
        await btn.wait_for(state="visible", timeout=10000)
        await btn.click()
        await asyncio.sleep(3)
        print(f"[OAUTH] ✓ Klik Continue")
    except Exception as e:
        print(f"[OAUTH] ⚠️ Tombol Continue tidak ditemukan: {e}")

    if await _detect_account_deactivated(page, wait_ms=3000):
        raise AccountDeactivatedError(email, "setelah Continue (email)")

    # 3. Password
    print(f"[OAUTH] Cek password field...")
    await asyncio.sleep(2)
    try:
        pwd_input = page.locator(
            'input[type="password"], input[name="password"], '
            'input[autocomplete="current-password"]'
        ).first
        await pwd_input.wait_for(state="visible", timeout=10000)
        await pwd_input.click()
        await pwd_input.fill("")
        await pwd_input.press_sequentially(password, delay=50)
        await asyncio.sleep(0.5)
        print(f"[OAUTH] ✓ Password diisi")

        btn = page.locator(
            'button[type="submit"]:has-text("Continue"), '
            'button[type="submit"]:has-text("Log in"), '
            'button[type="submit"]:has-text("Sign in"), '
            'button[type="submit"]'
        ).first
        await btn.wait_for(state="visible", timeout=10000)
        await btn.click()
        await asyncio.sleep(4)
        print(f"[OAUTH] ✓ Klik Login")
    except Exception as e:
        print(f"[OAUTH] ⚠️ Password field tidak muncul: {e}")

    if await _detect_account_deactivated(page, wait_ms=2000):
        raise AccountDeactivatedError(email, "setelah submit password")

    # ============================================================
    # 3b. PHONE — reuse / rotate sesuai OTPINSTAN_REUSE_COUNT
    # ============================================================
    max_reuse = config.OTPINSTAN_REUSE_COUNT

    if skip_phone:
        if await _check_phone_page_quick(page, wait_ms=2500):
            print(f"[OAUTH] ✗ Halaman phone muncul padahal skip_phone=True")
            print(f"[OAUTH]   Akun BELUM verify nomor — pakai mode 'oauth' biasa")
            state["phone_result"] = {"ok": False, "reason": "phone_required"}
            return False
        print(f"[OAUTH] ✓ Tidak ada halaman phone (akun sudah verified)")
        state["phone_result"] = None
    else:
        reuse_order = None
        if shared_ctx.get("order_id") and shared_ctx.get("phone"):
            used = shared_ctx.get("used_count", 0)
            if used < max_reuse:
                reuse_order = {
                    "order_id": shared_ctx["order_id"],
                    "phone": shared_ctx["phone"],
                }
                print(f"[OAUTH] ♻️ Reuse nomor +62{shared_ctx['phone']} "
                      f"(slot {used+1}/{max_reuse})")
            else:
                print(f"[OAUTH] 🔄 Nomor lama sudah {used}/{max_reuse} slot penuh — rotate")
                _finalize_order(
                    otpinstan_client, shared_ctx["order_id"], used,
                )
                shared_ctx["order_id"] = None
                shared_ctx["phone"] = None
                shared_ctx["last_otp"] = None
                shared_ctx["used_count"] = 0

        phone_result = await handle_phone_verification(
            page, otpinstan_client=otpinstan_client,
            reuse_order=reuse_order,
        )
        state["phone_result"] = phone_result

        if (phone_result and phone_result.get("ok")
                and not reuse_order
                and phone_result.get("order_id")):
            shared_ctx["order_id"] = phone_result["order_id"]
            shared_ctx["phone"] = phone_result["phone"]
            shared_ctx["used_count"] = 0
            print(f"[OAUTH] ▸ Order baru {shared_ctx['order_id']} disimpan "
                  f"(slot 0/{max_reuse})")

        if phone_result is not None and not phone_result.get("ok"):
            print(f"[OAUTH] ✗ Phone gagal: {phone_result.get('reason')}")
            return False

    if await _detect_account_deactivated(page, wait_ms=1500):
        raise AccountDeactivatedError(email, "setelah phone")

    # ============================================================
    # 4. OTP EMAIL
    # ============================================================
    print(f"[OAUTH] Cek field verifikasi OTP...")
    await asyncio.sleep(3)
    otp_field_found = False
    try:
        otp_input = page.locator(
            'input[autocomplete="one-time-code"], '
            'input[name="code"], '
            'input[placeholder*="code" i], '
            'input[placeholder*="verification" i], '
            'input[inputmode="numeric"][maxlength="6"]'
        ).first
        await otp_input.wait_for(state="visible", timeout=10000)
        otp_field_found = True
        print(f"[OAUTH] ⚠️ OTP email diminta")
    except Exception:
        print(f"[OAUTH] Tidak ada OTP email")

    if otp_field_found:
        verify_code = None
        pr = state.get("phone_result") or {}
        from_otpinstan = bool(pr.get("order_id") and otpinstan_client)

        if from_otpinstan:
            last_otp = shared_ctx.get("last_otp")
            print(f"[OAUTH] Ambil OTP via OTP Instan "
                  f"(order={pr['order_id']}, last_otp={last_otp})...")
            try:
                result = await asyncio.to_thread(
                    otpinstan_client.wait_for_new_otp,
                    pr["order_id"], last_otp,
                    config.OTPINSTAN_PHONE_TIMEOUT,
                    config.OTPINSTAN_POLL_INTERVAL,
                )
            except Exception as e:
                print(f"[OAUTH] ✗ OTP Instan error: {e}")
                result = None

            if result and result.get("otp"):
                verify_code = result["otp"]
                shared_ctx["last_otp"] = verify_code
                state["otp_used"] = True
                print(f"[OAUTH] ✓ OTP baru (last_otp sekarang={verify_code})")
            else:
                print(f"[OAUTH] ✗ OTP Instan tidak dapat kode baru")
                try:
                    status_resp = otpinstan_client.check(pr["order_id"])
                    status = status_resp.get("status") if status_resp.get("success") else "unknown"
                    print(f"[OAUTH]   order status: {status}")
                    if status in ("cancelled", "finished", "expired", "unknown"):
                        print(f"[OAUTH]   → reset order (dead), akun berikut pakai order baru")
                        shared_ctx["order_id"] = None
                        shared_ctx["phone"] = None
                        shared_ctx["last_otp"] = None
                        shared_ctx["used_count"] = 0
                except Exception as e:
                    print(f"[OAUTH]   status check error: {e}")
                return False

        elif mail_id is not None and smsbower_client is not None:
            print(f"[OAUTH] Ambil OTP via SMSBower (mailId={mail_id})...")
            try:
                verify_code = await asyncio.to_thread(
                    smsbower_client.wait_for_code, mail_id,
                    config.SMSBOWER_CODE_TIMEOUT,
                    config.SMSBOWER_CODE_INTERVAL,
                )
            except Exception as e:
                print(f"[OAUTH] ✗ SMSBower error: {e}")
                verify_code = None
            if verify_code:
                state["otp_used"] = True
            else:
                print(f"[OAUTH] Reopen activation (status=5)...")
                try:
                    smsbower_client.set_status(mail_id, 5)
                    await asyncio.sleep(2)
                    verify_code = await asyncio.to_thread(
                        smsbower_client.wait_for_code, mail_id,
                        config.SMSBOWER_CODE_TIMEOUT,
                        config.SMSBOWER_CODE_INTERVAL,
                    )
                except Exception as e:
                    print(f"[OAUTH] ✗ Reopen gagal: {e}")
                    verify_code = None
                if verify_code:
                    state["otp_used"] = True

        elif listener is not None:
            print(f"[OAUTH] Ambil kode via IMAP...")
            try:
                verify_code = await asyncio.to_thread(
                    listener.wait_for_otp, email, config.OTP_TIMEOUT,
                )
            except (asyncio.TimeoutError, TimeoutError) as e:
                print(f"[OAUTH] ✗ IMAP OTP timeout: {e}")
                return False
            if verify_code:
                state["otp_used"] = True
        else:
            print(f"[OAUTH] ✗ Tidak ada sumber OTP email")
            return False

        if not verify_code:
            print(f"[OAUTH] ✗ Kode OTP kosong")
            return False

        print(f"[OAUTH] ✓ Kode OTP email: {verify_code}")

        try:
            otp_input = page.locator(
                'input[autocomplete="one-time-code"], '
                'input[name="code"], '
                'input[placeholder*="code" i], '
                'input[inputmode="numeric"][maxlength="6"]'
            ).first
            await otp_input.click()
            await otp_input.fill("")
            await otp_input.press_sequentially(verify_code, delay=80)
            await asyncio.sleep(0.5)
            print(f"[OAUTH] ✓ Kode diisi")
        except Exception as e:
            print(f"[OAUTH] ⚠️ Gagal isi kode: {e}")

        try:
            btn = page.locator(
                'button[type="submit"]:has-text("Continue"), '
                'button[type="submit"]:has-text("Verify"), '
                'button[type="submit"]:has-text("Confirm"), '
                'button:has-text("Continue"), '
                'button[type="submit"]'
            ).first
            await btn.wait_for(state="visible", timeout=10000)
            await btn.click()
            await asyncio.sleep(4)
            print(f"[OAUTH] ✓ Kode OTP disubmit")
        except Exception as e:
            print(f"[OAUTH] ⚠️ Submit kode gagal: {e}")
        await asyncio.sleep(3)

        # Increment slot OTP Instan
        if from_otpinstan:
            shared_ctx["used_count"] = shared_ctx.get("used_count", 0) + 1
            used = shared_ctx["used_count"]
            print(f"[OAUTH] ▸ OTP Instan slot terpakai: {used}/{max_reuse} "
                  f"(order={pr['order_id']})")
            if used >= max_reuse:
                print(f"[OAUTH] ▸ Nomor sudah penuh — akun berikut rotate nomor baru")

    if await _detect_account_deactivated(page, wait_ms=1500):
        raise AccountDeactivatedError(email, "setelah OTP")

    # 5. Consent
    print(f"[OAUTH] Tunggu halaman consent...")
    await asyncio.sleep(3)
    for attempt in range(3):
        try:
            btn = page.locator(
                'button:has-text("Authorize"), '
                'button:has-text("Allow"), '
                'button:has-text("Accept"), '
                'button:has-text("Continue"), '
                'button[type="submit"]'
            ).first
            await btn.wait_for(state="visible", timeout=8000)
            btn_text = (await btn.text_content() or "").strip()
            print(f"[OAUTH] Klik tombol consent: {btn_text!r}")
            await btn.click()
            try:
                await page.wait_for_url("**localhost:1455**", timeout=15000)
                print(f"[OAUTH] ✓ Redirect ke callback")
            except Exception:
                print(f"[OAUTH] ⚠️ Consent diklik, redirect belum terdeteksi")
            break
        except Exception as e:
            print(f"[OAUTH] Consent attempt {attempt + 1}: {e}")
            await asyncio.sleep(2)

    if await _detect_account_deactivated(page, wait_ms=1000):
        raise AccountDeactivatedError(email, "setelah consent")
    return True


# ============================================================
# OAUTH — capture → chatgpt.com → exchange → save 3 token
# ============================================================
async def oauth_one_account(email: str, password: str, listener,
                              otpinstan_client=None, smsbower_client=None,
                              mail_id=None, skip_phone=False,
                              shared_ctx=None) -> bool:
    if shared_ctx is None:
        shared_ctx = {}

    code_verifier, code_challenge = _generate_pkce()
    oauth_state = secrets.token_urlsafe(16)
    auth_url = _build_auth_url(code_challenge, oauth_state)

    proxy_url = _pick_proxy_for_account()

    mode_tag = "DIRECT" if skip_phone else "WITH-PHONE"
    print(f"[OAUTH-{mode_tag}] Code verifier: {code_verifier[:20]}...")
    print(f"[OAUTH-{mode_tag}] State: {oauth_state}")
    print(f"[OAUTH-{mode_tag}] proxy: {mask_proxy(proxy_url)}")

    async with async_playwright() as p:
        launch_kwargs = {
            "headless": False,
            "args": [
                "--no-sandbox", "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
            ],
        }
        if config.BROWSER_CHANNEL and config.BROWSER_CHANNEL.lower() != "chromium":
            launch_kwargs["channel"] = config.BROWSER_CHANNEL

        browser = await p.chromium.launch(**launch_kwargs)

        ctx_kwargs = {"viewport": {"width": 1280, "height": 900}, "locale": "en-US"}
        p_settings = playwright_proxy(proxy_url)
        if p_settings:
            ctx_kwargs["proxy"] = p_settings

        context = await browser.new_context(**ctx_kwargs)
        await context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        page = await context.new_page()
        state = {"phone_result": None, "otp_used": False}
        ok_final = False

        code_holder = {"code": None, "state": None, "error": None}
        captured = {"done": False}

        def _try_capture(url: str):
            if captured["done"]:
                return
            if "localhost:1455" not in url:
                return
            if "code=" not in url and "error=" not in url:
                return
            info = _parse_callback_url(url)
            code_holder["code"] = info.get("code")
            code_holder["state"] = info.get("state")
            code_holder["error"] = info.get("error")
            if info.get("code"):
                captured["done"] = True
                print(f"[OAUTH] ✓ Code captured: {info['code'][:40]}...")
            elif info.get("error"):
                captured["done"] = True
                print(f"[OAUTH] ✗ Callback error: {info['error']}")

        def on_request(request):
            _try_capture(request.url)

        def on_framenavigated(frame):
            if frame == page.main_frame:
                _try_capture(frame.url)

        page.on("request", on_request)
        page.on("framenavigated", on_framenavigated)

        try:
            print(f"[OAUTH-{mode_tag}] Buka auth URL...")
            await page.goto(auth_url, wait_until="domcontentloaded")
            await asyncio.sleep(2)

            try:
                login_ok = await do_oauth_login_flow(
                    page, email, password, listener,
                    otpinstan_client=otpinstan_client,
                    smsbower_client=smsbower_client,
                    mail_id=mail_id,
                    state=state,
                    skip_phone=skip_phone,
                    shared_ctx=shared_ctx,
                )
            except AccountDeactivatedError as e:
                print(f"[OAUTH] ✗ {e}")
                await delete_account_creds(email)
                return False

            if not login_ok:
                print(f"[OAUTH] ✗ Login flow gagal")
                return False

            if not captured["done"]:
                print(f"[OAUTH] Tunggu code dari callback...")
                for i in range(45):
                    _try_capture(page.url)
                    if captured["done"]:
                        break
                    if i % 5 == 0 and i > 0:
                        print(f"[OAUTH]   Waiting ({i}s), url={page.url[:80]}")
                    await asyncio.sleep(1)

            if not code_holder["code"]:
                print(f"[OAUTH] ✗ Code tidak tertangkap. url={page.url[:120]}")
                return False

            if code_holder.get("state") and code_holder["state"] != oauth_state:
                print(f"[OAUTH] ⚠️ State mismatch (expected={oauth_state[:10]}, "
                      f"got={code_holder['state'][:10]})")

            # STEP 1: balik ke chatgpt.com → accessToken
            print(f"\n[OAUTH] ➜ STEP 1: balik ke chatgpt.com → accessToken...")
            chatgpt_session = await _fetch_chatgpt_session(page)

            if chatgpt_session:
                print(f"[OAUTH] ✓ accessToken dari chatgpt.com: "
                      f"{chatgpt_session['accessToken'][:30]}...")
            else:
                print(f"[OAUTH] ⚠️ Gagal ambil session chatgpt.com")

            # STEP 2: exchange code → refreshToken + idToken
            print(f"\n[OAUTH] ➜ STEP 2: exchange code → refreshToken + idToken...")
            oauth_tokens = await _exchange_code_for_tokens(
                code_holder["code"], code_verifier, email,
                proxy_url=proxy_url,
            )

            if oauth_tokens:
                rt = oauth_tokens.get('refreshToken') or ''
                it = oauth_tokens.get('idToken') or ''
                print(f"[OAUTH] ✓ refreshToken: {rt[:30] if rt else '(kosong)'}...")
                print(f"[OAUTH] ✓ idToken     : {it[:30] if it else '(kosong)'}...")
            else:
                print(f"[OAUTH] ⚠️ Exchange gagal → refreshToken & idToken kosong")

            # STEP 3: merge
            if chatgpt_session and chatgpt_session.get("accessToken"):
                access = chatgpt_session["accessToken"]
                user = chatgpt_session.get("user") or {}
                expires = chatgpt_session.get("expires")
                refresh = (oauth_tokens or {}).get("refreshToken") or ""
                id_tok = (oauth_tokens or {}).get("idToken") or ""
                resolved_email = user.get("email") or email
                src = "chatgpt-session"
            elif oauth_tokens:
                access = oauth_tokens["accessToken"]
                refresh = oauth_tokens["refreshToken"]
                id_tok = oauth_tokens["idToken"]
                expires = oauth_tokens["expires"]
                resolved_email = oauth_tokens["user"]["email"]
                src = "oauth-exchange"
                print(f"[OAUTH] ⚠️ Fallback: pakai OAuth accessToken (session gagal)")
            else:
                print(f"[OAUTH] ✗ Tidak ada token dari session maupun exchange")
                return False

            token_data = {
                "accessToken": access,
                "refreshToken": refresh,
                "idToken": id_tok,
                "expires": expires,
                "user": {"email": resolved_email},
                "account": {},
                "statsigContext": {},
            }

            upsert_token(resolved_email, token_data)

            print(f"\n[OAUTH] {'='*56}")
            print(f"[OAUTH] ✅ TOKEN DISIMPAN: {resolved_email}")
            print(f"[OAUTH] {'='*56}")
            print(f"[OAUTH]   accessToken : {access[:40]}...  (src={src})")
            print(f"[OAUTH]   refreshToken: {(refresh[:40] if refresh else '(KOSONG)')}...")
            print(f"[OAUTH]   idToken     : {(id_tok[:40] if id_tok else '(KOSONG)')}...")
            print(f"[OAUTH]   expires     : {expires}")
            print(f"[OAUTH] {'='*56}")

            missing = []
            if not refresh:
                missing.append("refreshToken")
            if not id_tok:
                missing.append("idToken")
            if missing:
                print(f"\n[OAUTH] ⚠️ WARNING: {', '.join(missing)} kosong")
                print(f"[OAUTH]   Penyebab:")
                print(f"[OAUTH]     1. Exchange endpoint tidak reachable via proxy {mask_proxy(proxy_url)}")
                print(f"[OAUTH]     2. Code expired (>10 menit) atau sudah dipakai")
                print(f"[OAUTH]     3. Coba tanpa proxy: set PROXY_DISABLE=true di .env")

            ok_final = True
            return True

        except Exception as e:
            print(f"[OAUTH] ✗ Error: {e}")
            import traceback
            traceback.print_exc()
            return False
        finally:
            # === OTP INSTAN: TIDAK auto-cancel ===
            # Order tetap open sampai end of run
            # KECUALI akun pertama gagal sebelum dapat OTP → cancel biar refund
            pr = state.get("phone_result") or {}
            if (otpinstan_client and pr.get("order_id")
                    and not state.get("otp_used")
                    and not ok_final
                    and not shared_ctx.get("order_id")):
                print(f"[OTPINSTAN] Akun pertama gagal sebelum OTP → cancel order")
                _cancel_otpinstan_safe(otpinstan_client, pr["order_id"])

            try:
                await context.close()
                await browser.close()
            except Exception:
                pass


# ============================================================
# Runner: oauth / oauth-direct
# ============================================================
async def run_oauth_mode(filter_word: str = "", skip_phone: bool = False):
    emails = load_generated_emails()
    if not emails:
        print(f"✗ Tidak ada akun di output/emails.json")
        return

    filt = filter_word.lower()
    targets = [
        e for e in emails
        if e.get("password")
        and (not filt or filt in e.get("email", "").lower())
    ]
    if not targets:
        print(f"✗ Tidak ada akun cocok (filter='{filter_word}')")
        return

    mode_name = "OAUTH-DIRECT (no phone)" if skip_phone else "OAUTH (with phone)"
    print("=" * 60)
    print(f"MODE: {mode_name}")
    print(f"Target        : {len(targets)} akun")
    print(f"Filter        : {filter_word or '(semua)'}")
    print(f"Redirect URI  : {OAUTH_REDIRECT_URI}")
    print(f"Skip phone    : {skip_phone}")
    print(f"Proxy         : {_proxy_summary()}")
    print(f"Token flow    : capture code → chatgpt.com accessToken")
    print(f"                → oauth exchange → refreshToken + idToken")
    if not skip_phone:
        n = config.OTPINSTAN_REUSE_COUNT
        print(f"OTP Instan    : ♻️ 1 nomor = {n} akun (rotate setelah {n} slot)")
        print(f"Order cancel  : {'✓ auto cancel at end' if config.OTPINSTAN_CANCEL_AT_END else '❌ tidak (manual/auto-timeout)'}")
    print("=" * 60)

    otpinstan_client = None
    if not skip_phone:
        otpinstan_client = _make_otpinstan_client()
        if otpinstan_client:
            try:
                bal = otpinstan_client.get_balance()
                if bal.get("success"):
                    print(f"[OTPINSTAN] Saldo: {bal.get('balance_formatted')}")
            except Exception as e:
                print(f"[OTPINSTAN] ⚠️ Cek saldo error: {e}")

    smsbower_client = _make_smsbower_client()

    listener = None
    if config.IMAP_USER:
        print(f"[IMAP-LISTEN] Nyalakan listener (folders={config.IMAP_FOLDERS})...")
        listener = create_listener(
            imap_server=config.IMAP_SERVER, imap_port=config.IMAP_PORT,
            imap_user=config.IMAP_USER, imap_password=config.IMAP_PASSWORD,
            folders=config.IMAP_FOLDERS,
            poll_interval=config.IMAP_POLL_INTERVAL,
        )
        try:
            baseline = listener.start()
            print(f"[IMAP-LISTEN] ✓ Aktif (baseline: {baseline})\n")
        except Exception as e:
            print(f"⚠️ IMAP listener gagal: {e}")
            listener = None

    # Shared context
    shared_ctx = {
        "order_id": None,
        "phone": None,
        "last_otp": None,
        "used_count": 0,
    }
    max_reuse = config.OTPINSTAN_REUSE_COUNT

    results = []
    try:
        for idx, e in enumerate(targets, 1):
            email_addr = e["email"]
            password = e["password"]
            mail_id = e.get("mail_id")
            provider = e.get("provider", "local")

            print(f"\n{'='*60}\n[OAUTH {idx}/{len(targets)}] "
                  f"{email_addr} (provider={provider})\n{'='*60}")
            if shared_ctx.get("phone"):
                used = shared_ctx.get("used_count", 0)
                print(f"[OAUTH] ♻️ Nomor aktif: +62{shared_ctx['phone']} "
                      f"(slot {used}/{max_reuse})")

            try:
                ok = await oauth_one_account(
                    email_addr, password, listener,
                    otpinstan_client=otpinstan_client,
                    smsbower_client=smsbower_client,
                    mail_id=mail_id,
                    skip_phone=skip_phone,
                    shared_ctx=shared_ctx,
                )
            except Exception as ex:
                print(f"[OAUTH] ✗ Exception: {ex}")
                import traceback
                traceback.print_exc()
                ok = False

            if ok:
                update_email_status(email_addr, "oauth_ok")
                results.append({"email": email_addr, "ok": True})
            else:
                update_email_status(email_addr, "oauth_failed")
                results.append({"email": email_addr, "ok": False})
            await asyncio.sleep(2)
    finally:
        if listener:
            listener.stop()

    # END OF RUN — finalize order
    if shared_ctx.get("order_id") and otpinstan_client:
        used = shared_ctx.get("used_count", 0)
        print(f"\n[OTPINSTAN] {'='*56}")
        print(f"[OTPINSTAN] Order {shared_ctx['order_id']} — "
              f"slot {used}/{max_reuse}")
        print(f"[OTPINSTAN] Nomor: +62{shared_ctx['phone']}")
        print(f"[OTPINSTAN] Last OTP: {shared_ctx.get('last_otp')}")
        print(f"[OTPINSTAN] {'='*56}")

        if config.OTPINSTAN_CANCEL_AT_END:
            _finalize_order(otpinstan_client, shared_ctx["order_id"], used)
        else:
            print(f"[OTPINSTAN] Biarkan auto-timeout/finish (OTPINSTAN_CANCEL_AT_END=false)")
            print(f"[OTPINSTAN] Manual: buka dashboard → finish")
            print(f"[OTPINSTAN] Atau set OTPINSTAN_CANCEL_AT_END=true")

    ok_count = sum(1 for r in results if r["ok"])
    print("\n" + "=" * 60)
    print(f"RINGKASAN {mode_name}: {ok_count}/{len(results)} sukses")
    print("=" * 60)

    if ok_count > 0:
        print("\n[VERIFY] Cek kelengkapan token di tokens.json...")
        from token_store import load_tokens
        all_tokens = load_tokens()
        target_emails = {r["email"].lower() for r in results if r["ok"]}
        for t in all_tokens:
            if t.get("email", "").lower() in target_emails:
                acc = "✓" if t.get("access_token") else "✗"
                ref = "✓" if t.get("refresh_token") else "✗"
                idt = "✓" if t.get("id_token") else "✗"
                print(f"  {t['email']:40}  "
                      f"accessToken={acc}  refreshToken={ref}  idToken={idt}")


# ============================================================
# MAIN
# ============================================================
def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    mode = sys.argv[1].lower()
    args = sys.argv[2:]

    if mode == "create":
        count = int(args[0]) if args and args[0].isdigit() else None
        asyncio.run(run_create_mode(count))

    elif mode == "check":
        filter_word = ""
        include_expired = False
        for a in args:
            if a == "--all":
                include_expired = True
            elif not a.startswith("-"):
                filter_word = a
        asyncio.run(run_check_mode(filter_word, include_expired))

    elif mode == "token":
        filter_word = args[0] if args else ""
        asyncio.run(run_token_mode(filter_word))

    elif mode == "export":
        run_export_mode()

    elif mode == "oauth":
        skip_phone = "--no-phone" in args
        filter_word = ""
        for a in args:
            if a.startswith("-"):
                continue
            filter_word = a
            break
        asyncio.run(run_oauth_mode(filter_word, skip_phone=skip_phone))

    elif mode == "oauth-direct":
        filter_word = ""
        for a in args:
            if a.startswith("-"):
                continue
            filter_word = a
            break
        asyncio.run(run_oauth_mode(filter_word, skip_phone=True))

    else:
        print(f"Unknown mode: {mode}")
        print(__doc__)


if __name__ == "__main__":
    main()