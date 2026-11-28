"""offer_logger.py — Log hasil cek offer ke file (append-only)."""
import json
import os
from datetime import datetime

OUTPUT_DIR = "output"
os.makedirs(OUTPUT_DIR, exist_ok=True)

OFFER_LOG = os.path.join(OUTPUT_DIR, "offer_checks.log")
OFFER_JSON = os.path.join(OUTPUT_DIR, "offer_checks.json")


def log_offer_check(email: str, result: dict, source: str = "auto") -> dict:
    """
    Log hasil cek offer ke .log + .json.

    Args:
        email: alamat email akun
        result: dict hasil dari check_offer_protocol()
        source: "auto" (dari chatgpt_auto) | "batch" (dari check_offers)

    Return: entry dict yang di-log.
    """
    ts = datetime.utcnow().isoformat() + "Z"

    # Entry ringkas
    entry = {
        "timestamp": ts,
        "source": source,
        "email": email,
        "ok": result.get("ok", False),
        "reason": result.get("reason") if not result.get("ok") else None,
    }

    if result.get("ok"):
        acc = result.get("account") or {}
        plus = result.get("plus") or {}
        biz = result.get("business") or {}
        entry.update({
            "account_id": acc.get("account_id"),
            "plan_type": acc.get("plan_type"),
            "country": acc.get("country"),
            "plus_state": plus.get("state"),
            "plus_reason": plus.get("reason"),
            "business_state": biz.get("state"),
            "business_reason": biz.get("reason"),
        })

    # 1. Append ke .log (plain text, gampang di-tail)
    with open(OFFER_LOG, "a", encoding="utf-8") as f:
        if entry["ok"]:
            f.write(
                f"[{ts}] [{source}] {email} | "
                f"country={entry.get('country')} | "
                f"plan={entry.get('plan_type')} | "
                f"plus={entry.get('plus_state')} | "
                f"business={entry.get('business_state')}\n"
            )
        else:
            f.write(
                f"[{ts}] [{source}] {email} | "
                f"ERROR: {entry.get('reason')}\n"
            )

    # 2. Append ke .json (array of objects)
    data = []
    if os.path.exists(OFFER_JSON):
        try:
            with open(OFFER_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            data = []

    # Simpan entry lengkap (dengan raw result untuk detail)
    entry_full = dict(entry)
    entry_full["raw"] = result
    data.append(entry_full)

    with open(OFFER_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    return entry


def get_offer_stats() -> dict:
    """Hitung statistik dari offer_checks.json."""
    if not os.path.exists(OFFER_JSON):
        return {"total": 0}

    try:
        with open(OFFER_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {"total": 0}

    total = len(data)
    ok_count = sum(1 for e in data if e.get("ok"))
    plus_eligible = sum(
        1 for e in data
        if e.get("ok") and e.get("plus_state") == "eligible"
    )
    biz_eligible = sum(
        1 for e in data
        if e.get("ok") and e.get("business_state") == "eligible"
    )

    return {
        "total": total,
        "ok": ok_count,
        "plus_eligible": plus_eligible,
        "business_eligible": biz_eligible,
    }