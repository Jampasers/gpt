"""token_store.py — Simpan token di tokens.json + export ke 9router.json."""
import json
import os
from datetime import datetime, timezone

TOKENS_FILE = "tokens.json"
NINE_ROUTER_FILE = "9router.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ============================================================
# LOAD / SAVE TOKENS.JSON
# ============================================================
def load_tokens() -> list[dict]:
    """Load semua token dari tokens.json. Return [] kalau belum ada."""
    if not os.path.exists(TOKENS_FILE):
        return []
    try:
        with open(TOKENS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return []
    except (json.JSONDecodeError, OSError):
        return []


def save_tokens_all(tokens: list[dict]) -> None:
    """Simpan seluruh array ke tokens.json (atomic write)."""
    tmp = TOKENS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(tokens, f, indent=2, ensure_ascii=False)
    os.replace(tmp, TOKENS_FILE)


# ============================================================
# EXPORT → 9ROUTER.JSON
# ============================================================
def export_to_9router(quiet: bool = False) -> str:
    """Export semua token dari tokens.json ke 9router.json."""
    tokens = load_tokens()

    router_data = []
    for t in tokens:
        access = t.get("access_token") or ""
        refresh = t.get("refresh_token") or ""
        id_token = t.get("id_token") or ""
        email = t.get("email") or ""

        if not access:
            continue

        router_data.append({
            "accessToken": access,
            "idToken": id_token,
            "refreshToken": refresh,
            "email": email,
        })

    tmp = NINE_ROUTER_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(router_data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, NINE_ROUTER_FILE)

    if not quiet:
        print(f"[9ROUTER] Export {len(router_data)} token → {NINE_ROUTER_FILE}")
    return NINE_ROUTER_FILE


def sync_all_exports() -> dict:
    """Re-export semua token ke 9router.json. Return stats."""
    tokens = load_tokens()
    path = export_to_9router()
    count = len([t for t in tokens if t.get("access_token")])
    return {
        "tokens_total": len(tokens),
        "9router_path": path,
        "9router_count": count,
    }


# ============================================================
# UPSERT (insert / update 1 token)
# ============================================================
def upsert_token(email: str, session: dict) -> dict:
    """Insert atau update token untuk email tertentu di tokens.json."""
    user = session.get("user") or {}
    account = session.get("account") or {}
    statsig_country = (session.get("statsigContext") or {}).get("country")

    entry = {
        "email": email,
        "access_token": session.get("accessToken") or "",
        "refresh_token": session.get("refreshToken") or "",
        "id_token": session.get("idToken") or "",
        "expires": session.get("expires"),
        "user": {
            "id": user.get("id"),
            "name": user.get("name"),
            "email": user.get("email"),
            "image": user.get("image"),
            "picture": user.get("picture"),
            "idp": user.get("idp"),
            "iat": user.get("iat"),
        },
        "account": {
            "id": account.get("id"),
            "plan_type": account.get("plan_type"),
            "structure": account.get("structure"),
        },
        "country": statsig_country,
        "saved_at": now_iso(),
    }

    tokens = load_tokens()
    for i, t in enumerate(tokens):
        if t.get("email", "").lower() == email.lower():
            tokens[i] = entry
            save_tokens_all(tokens)
            export_to_9router()
            return entry

    tokens.append(entry)
    save_tokens_all(tokens)
    export_to_9router()
    return entry


# ============================================================
# DELETE (baru)  # [FIX]
# ============================================================
def delete_token(email: str) -> bool:
    """
    Hapus entry dengan email tertentu dari tokens.json + re-export 9router.json.

    Return True kalau ada yang terhapus, False kalau tidak ditemukan.
    """
    tokens = load_tokens()
    before = len(tokens)
    tokens = [
        t for t in tokens
        if (t.get("email") or "").lower() != email.lower()
    ]
    if len(tokens) == before:
        return False
    save_tokens_all(tokens)
    export_to_9router(quiet=True)
    return True


# ============================================================
# QUERY
# ============================================================
def find_token(email: str) -> dict | None:
    """Cari token by email (exact, case-insensitive)."""
    tokens = load_tokens()
    for t in tokens:
        if t.get("email", "").lower() == email.lower():
            return t
    return None


def filter_tokens(filter_word: str = "",
                  include_expired: bool = False) -> list[dict]:
    """Filter token by email substring + expired check."""
    tokens = load_tokens()
    filt = filter_word.lower()
    result = []
    for t in tokens:
        email = t.get("email", "")
        if filt and filt not in email.lower():
            continue
        if not t.get("access_token"):
            continue
        if not include_expired and is_expired(t.get("expires")):
            print(f"[TOKENS] Skip expired: {email}")
            continue
        result.append(t)
    return result


# ============================================================
# EXPIRED CHECK
# ============================================================
def is_expired(expires_str: str, buffer_seconds: int = 60) -> bool:
    """Cek apakah token expired."""
    if not expires_str:
        return True
    try:
        exp = datetime.fromisoformat(expires_str.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        return (exp - now).total_seconds() < buffer_seconds
    except (ValueError, TypeError):
        return True


# ============================================================
# STATS
# ============================================================
def stats() -> dict:
    """Statistik tokens.json."""
    tokens = load_tokens()
    total = len(tokens)
    valid = sum(1 for t in tokens if not is_expired(t.get("expires")))
    expired = total - valid
    return {
        "total": total,
        "valid": valid,
        "expired": expired,
    }