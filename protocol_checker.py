"""
protocol_checker.py — Cek offer via protokol murni (tanpa browser).
"""
import time

import requests

from proxy_helper import (
    pick_random_proxy,
    requests_proxy,
    mask_proxy,
)
from token_store import (
    load_tokens,
    filter_tokens,
    find_token,
    is_expired,
)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

BASE_HEADERS = {
    "User-Agent": UA,
    "accept-language": "en-US,en;q=0.9",
    "Accept": "*/*",
    "Referer": "https://chatgpt.com/",
}

CURRENCY_MAP = {
    "US": "USD", "JP": "JPY", "GB": "GBP", "CA": "CAD",
    "AU": "AUD", "SG": "SGD", "ID": "IDR", "IN": "INR",
    "KR": "KRW", "HK": "HKD", "TW": "TWD", "DE": "EUR",
    "FR": "EUR", "NL": "EUR", "IT": "EUR", "ES": "EUR",
}


def _get(session: requests.Session, url: str,
         headers: dict, timeout: int = 15) -> dict | None:
    try:
        r = session.get(url, headers=headers, timeout=timeout)
        if r.status_code != 200:
            return {"_http_status": r.status_code, "_error": r.text[:200]}
        return r.json()
    except Exception as e:
        return {"_error": str(e)}


def check_offer_protocol(access_token: str, proxy: str = None,
                          timeout: int = 15) -> dict:
    session = requests.Session()

    # Kalau proxy=None → ambil random dari proxies.txt
    if proxy is None:
        proxy = pick_random_proxy()

    if proxy:
        session.proxies = requests_proxy(proxy)
        print(f"[PROTO] proxy: {mask_proxy(proxy)}")

    headers = dict(BASE_HEADERS, Authorization="Bearer " + access_token)

    acc = _get(
        session,
        "https://chatgpt.com/backend-api/accounts/check/v4-2023-04-27",
        headers, timeout,
    )
    if not acc or "_error" in acc or "_http_status" in acc:
        reason = "Account check gagal"
        if acc and "_http_status" in acc:
            reason += f" (HTTP {acc['_http_status']})"
        elif acc and "_error" in acc:
            reason += f": {acc['_error']}"
        return {"ok": False, "reason": reason}

    default_acc = (acc.get("accounts") or {}).get("default") or {}
    account = default_acc.get("account") or {}
    if not account:
        return {"ok": False, "reason": "Tidak ada default account"}
    if account.get("structure") != "personal":
        return {"ok": False, "reason": "Default workspace bukan personal"}

    account_id = account.get("account_id")
    plan_type = account.get("plan_type")
    campaigns = default_acc.get("eligible_promo_campaigns") or {}
    plus_id = (campaigns.get("plus") or {}).get("id")
    team_id = (campaigns.get("team") or {}).get("id")

    me = _get(session, "https://chatgpt.com/backend-api/me", headers, timeout)
    country = "US"
    email = None
    name = None
    if me and "_error" not in me and "_http_status" not in me:
        country = (me.get("country") or "US").upper()
        email = me.get("email")
        name = me.get("name")

    def check_coupon(coupon_id: str) -> dict:
        if not coupon_id:
            return {"state": "not_listed", "campaign": "not_listed",
                    "reason": "Campaign tidak terdaftar."}
        h = dict(headers, **{"ChatGPT-Account-Id": account_id})
        r = _get(
            session,
            "https://chatgpt.com/backend-api/promo_campaign/check_coupon"
            f"?coupon={coupon_id}&is_coupon_from_query_param=false",
            h, timeout,
        )
        if not r or "_error" in r:
            return {"state": "unknown", "campaign": "assigned",
                    "reason": f"Coupon check error: {r.get('_error', '?') if r else '?'}"}
        if "_http_status" in r:
            return {"state": "unknown", "campaign": "assigned",
                    "reason": f"Coupon check HTTP {r['_http_status']}"}
        red = r.get("redemption") or {}
        if (red.get("redeemed") or red.get("redeemed_by_user")
                or red.get("redeemed_by_workspace")):
            return {"state": "redeemed", "campaign": "assigned",
                    "reason": "Sudah pernah di-redeem."}
        if r.get("state") == "not_eligible":
            return {"state": "not_eligible", "campaign": "assigned",
                    "reason": "Tidak eligible untuk coupon ini."}
        if (r.get("state") == "eligible"
                and red.get("redeemed") is False
                and red.get("redeemed_by_user") is False
                and red.get("redeemed_by_workspace") is False):
            return {"state": "eligible", "campaign": "assigned",
                    "reason": "Eligible! Konfirmasi harga di checkout."}
        return {"state": "unknown", "campaign": "assigned",
                "reason": "Status tidak dikenali."}

    plus_result = check_coupon(plus_id)
    time.sleep(0.5)
    business_result = check_coupon(team_id)

    return {
        "ok": True,
        "account": {
            "email": email, "name": name,
            "account_id": account_id, "plan_type": plan_type,
            "country": country,
        },
        "plus": plus_result,
        "business": business_result,
    }


def check_offer_with_retry(access_token: str, max_attempts: int = 3,
                            delay_seconds: int = 60,
                            proxy: str = None) -> dict:
    last_result = None
    for attempt in range(1, max_attempts + 1):
        print(f"\n[PROTO] Percobaan {attempt}/{max_attempts}...")
        result = check_offer_protocol(access_token, proxy=proxy)
        last_result = result

        if not result.get("ok"):
            print(f"[PROTO] Gagal: {result.get('reason')}")
            return result

        plus_state = result["plus"]["state"]
        biz_state = result["business"]["state"]

        if plus_state == "not_listed" and biz_state == "not_listed":
            if attempt < max_attempts:
                print(f"[PROTO] Keduanya not_listed, tunggu {delay_seconds}s...")
                time.sleep(delay_seconds)
                continue
            else:
                print(f"[PROTO] Masih not_listed setelah {max_attempts} percobaan")
                return result
        else:
            return result
    return last_result


def check_offer_batch(filter_word: str = "",
                       proxy: str = None,
                       retry: bool = False,
                       include_expired: bool = False) -> list[dict]:
    tokens = filter_tokens(filter_word, include_expired=include_expired)
    if not tokens:
        print(f"[PROTO] Tidak ada token valid (filter='{filter_word}')")
        return []

    print(f"[PROTO] Cek {len(tokens)} akun via protokol murni...")
    results = []

    for i, t in enumerate(tokens, 1):
        email = t.get("email", "?")
        token = t.get("access_token", "")
        print(f"\n[{i}/{len(tokens)}] {email}")

        # Kalau proxy=None → tiap akun ambil random proxy dari proxies.txt
        if retry:
            result = check_offer_with_retry(token, proxy=proxy)
        else:
            result = check_offer_protocol(token, proxy=proxy)

        result["email"] = email
        results.append(result)

        if result.get("ok"):
            plus = result["plus"]["state"]
            biz = result["business"]["state"]
            print(f"    Plus={plus:12} Business={biz}")
        else:
            print(f"    ERROR: {result.get('reason', '?')}")

        time.sleep(1.0)

    return results


def print_protocol_results(results: list[dict]) -> None:
    print("\n" + "=" * 70)
    print(f"HASIL CEK PROTOKOL ({len(results)} akun)")
    print("=" * 70)

    icons = {
        "eligible": "✅", "not_eligible": "❌",
        "redeemed": "🔁", "not_listed": "⚪", "unknown": "❓",
    }

    for r in results:
        email = r.get("email", "?")
        if not r.get("ok"):
            print(f"❌ {email:40} ERROR: {r.get('reason', '?')[:40]}")
            continue
        acc = r["account"]
        plus = r["plus"]
        biz = r["business"]
        print(f"\n{email}")
        print(f"  Country : {acc.get('country')}  Plan: {acc.get('plan_type')}")
        print(f"  {icons.get(plus['state'], '❓')} Plus     : "
              f"{plus['state']:14} — {plus['reason'][:60]}")
        print(f"  {icons.get(biz['state'], '❓')} Business : "
              f"{biz['state']:14} — {biz['reason'][:60]}")

    total = len(results)
    ok_count = sum(1 for r in results if r.get("ok"))
    eligible_plus = sum(1 for r in results if r.get("ok")
                        and r["plus"]["state"] == "eligible")
    eligible_biz = sum(1 for r in results if r.get("ok")
                       and r["business"]["state"] == "eligible")
    print("\n" + "=" * 70)
    print(f"Total: {total} | OK: {ok_count}")
    print(f"Eligible Plus     : {eligible_plus}")
    print(f"Eligible Business : {eligible_biz}")
    print("=" * 70)