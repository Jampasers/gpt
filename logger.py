"""logger.py — Log email yang di-generate sebelum signup."""
import json
import os
from datetime import datetime

OUTPUT_DIR = "output"
os.makedirs(OUTPUT_DIR, exist_ok=True)

EMAILS_LOG = os.path.join(OUTPUT_DIR, "emails.log")
EMAILS_JSON = os.path.join(OUTPUT_DIR, "emails.json")


def log_generated_email(email_addr: str, password: str,
                        full_name: str, age: str,
                        status: str = "generated",
                        mail_id: str | int | None = None,
                        provider: str = "local") -> dict:
    """
    Catat email yang baru di-generate ke log + JSON.

    mail_id: SMSBower mailId (kalau pakai temp mail)
    provider: "local" (own domain + IMAP) | "smsbower"
    """
    entry = {
        "email": email_addr,
        "password": password,
        "full_name": full_name,
        "age": age,
        "status": status,
        "provider": provider,
        "created_at": datetime.utcnow().isoformat() + "Z",
        "updated_at": datetime.utcnow().isoformat() + "Z",
    }
    if mail_id is not None:
        entry["mail_id"] = str(mail_id)

    with open(EMAILS_LOG, "a", encoding="utf-8") as f:
        f.write(
            f"[{entry['created_at']}] {email_addr} | "
            f"pw={password} | name={full_name} | age={age} | "
            f"status={status} | provider={provider}"
            + (f" | mail_id={mail_id}" if mail_id is not None else "")
            + "\n"
        )

    data = []
    if os.path.exists(EMAILS_JSON):
        try:
            with open(EMAILS_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            data = []
    data.append(entry)
    with open(EMAILS_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    return entry


def load_generated_emails() -> list[dict]:
    if not os.path.exists(EMAILS_JSON):
        return []
    try:
        with open(EMAILS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return []
    except (json.JSONDecodeError, OSError):
        return []


def find_account(email: str) -> dict | None:
    """Cari akun by email (case-insensitive)."""
    for e in load_generated_emails():
        if e.get("email", "").lower() == email.lower():
            return e
    return None


def update_email_status(email_addr: str, status: str,
                        extra: dict | None = None) -> None:
    if not os.path.exists(EMAILS_JSON):
        return
    try:
        with open(EMAILS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return

    changed = False
    for entry in data:
        if entry.get("email") == email_addr:
            entry["status"] = status
            entry["updated_at"] = datetime.utcnow().isoformat() + "Z"
            if extra:
                entry.update(extra)
            changed = True
            break

    if changed:
        with open(EMAILS_JSON, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        with open(EMAILS_LOG, "a", encoding="utf-8") as f:
            f.write(
                f"[{datetime.utcnow().isoformat()}Z] "
                f"{email_addr} | status -> {status}\n"
            )