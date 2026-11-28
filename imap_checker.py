"""imap_checker.py — IMAP Gmail + verbose debug + exact To: match."""
import imaplib
import email
import re
import time
from datetime import datetime
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime


# ============================================================
# HELPER
# ============================================================
def _decode_header_value(value: str) -> str:
    if not value:
        return ""
    try:
        parts = decode_header(value)
        out = ""
        for part, enc in parts:
            if isinstance(part, bytes):
                out += part.decode(enc or "utf-8", errors="ignore")
            else:
                out += part
        return out
    except Exception:
        return value


def _extract_address_list(msg, headers=("To",)) -> list[str]:
    result = []
    for header in headers:
        raw_values = msg.get_all(header, [])
        if not raw_values:
            continue
        decoded = [_decode_header_value(v) for v in raw_values]
        for name, addr in getaddresses(decoded):
            if addr:
                result.append(addr.strip().lower())
    return result


def _get_body(msg) -> str:
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                try:
                    body += part.get_payload(decode=True).decode(errors="ignore")
                except Exception:
                    pass
            elif ctype == "text/html" and not body:
                try:
                    body += part.get_payload(decode=True).decode(errors="ignore")
                except Exception:
                    pass
    else:
        try:
            body = msg.get_payload(decode=True).decode(errors="ignore")
        except Exception:
            body = ""
    return body


def _parse_date(msg):
    raw = msg.get("Date", "")
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw)
    except Exception:
        return None


def _get_all_digits(text: str) -> list[str]:
    return re.findall(r"\b\d{6}\b", text)


def _extract_otp_context(body: str, code: str, window: int = 80) -> str:
    idx = body.find(code)
    if idx < 0:
        return ""
    start = max(0, idx - window)
    end = min(len(body), idx + len(code) + window)
    snippet = body[start:end].replace("\n", " ").replace("\r", " ")
    return re.sub(r"\s+", " ", snippet).strip()


def _extract_otp_smart(body: str) -> str | None:
    patterns = [
        r"(?:code|kode|verification|verify|otp)[^0-9]{0,50}(\d{6})",
        r"(\d{6})[^0-9]{0,50}(?:is your|adalah|verification|code)",
    ]
    for pat in patterns:
        m = re.search(pat, body, re.IGNORECASE)
        if m:
            return m.group(1)
    all_digits = re.findall(r"\b(\d{6})\b", body)
    if all_digits:
        return all_digits[-1]
    return None


# ============================================================
# CLASS RESULT
# ============================================================
class IMAPCheckResult:
    def __init__(self):
        self.ok = False
        self.server = None
        self.port = None
        self.user = None
        self.error = None
        self.inbox_count = 0
        self.latest_email = None
        self.checked_at = datetime.utcnow().isoformat() + "Z"

    def __repr__(self):
        if self.ok:
            return (
                f"IMAPCheckResult(ok=True, server={self.server}:{self.port}, "
                f"user={self.user}, inbox={self.inbox_count})"
            )
        return f"IMAPCheckResult(ok=False, error={self.error})"


# ============================================================
# PRE-FLIGHT: Test koneksi
# ============================================================
def test_imap_connection(imap_server: str, imap_port: int,
                          email_addr: str, password: str,
                          folder: str = "INBOX",
                          timeout: int = 15) -> IMAPCheckResult:
    result = IMAPCheckResult()
    result.server = imap_server
    result.port = imap_port
    result.user = email_addr

    mail = None
    try:
        print(f"[IMAP] Konek ke {imap_server}:{imap_port}...")
        imaplib._MAXLINE = 10_000_000
        mail = imaplib.IMAP4_SSL(imap_server, imap_port, timeout=timeout)
        print(f"[IMAP] Login sebagai {email_addr}...")
        mail.login(email_addr, password)

        status, data = mail.select(folder, readonly=True)
        if status != "OK":
            result.error = f"SELECT {folder} gagal: {status} {data}"
            return result

        status, data = mail.search(None, "ALL")
        if status == "OK" and data and data[0]:
            ids = data[0].split()
            result.inbox_count = len(ids)
            if ids:
                status, msg_data = mail.fetch(ids[-1], "(RFC822.HEADER)")
                if status == "OK" and msg_data and msg_data[0]:
                    try:
                        msg = email.message_from_bytes(msg_data[0][1])
                        result.latest_email = _decode_header_value(
                            msg.get("Subject", "(no subject)")
                        )[:80]
                    except Exception:
                        pass

        result.ok = True
        print(f"[IMAP] ✓ OK. Folder '{folder}': {result.inbox_count} email")
        if result.latest_email:
            print(f"[IMAP]   Terbaru: {result.latest_email}")

    except imaplib.IMAP4.error as e:
        result.error = f"IMAP error: {e}"
        print(f"[IMAP] ✗ {result.error}")
        print("[IMAP]   Hint: pakai App Password Gmail, bukan password biasa")
    except Exception as e:
        result.error = f"{type(e).__name__}: {e}"
        print(f"[IMAP] ✗ {result.error}")
    finally:
        if mail:
            try:
                mail.logout()
            except Exception:
                pass
    return result


# ============================================================
# DUMP SEMUA EMAIL
# ============================================================
def dump_all_emails(imap_server: str, imap_port: int,
                     imap_user: str, imap_password: str,
                     folder: str = "INBOX",
                     since_seconds: int = 3600,
                     max_emails: int = 50) -> list[dict]:
    emails = []
    mail = None
    try:
        mail = imaplib.IMAP4_SSL(imap_server, imap_port, timeout=15)
        mail.login(imap_user, imap_password)
        mail.select(folder)

        since = time.strftime(
            "%d-%b-%Y", time.gmtime(time.time() - since_seconds)
        )
        status, data = mail.search(None, f'(SINCE "{since}")')
        if status != "OK" or not data or not data[0]:
            print("[DUMP] Tidak ada email dalam window")
            return []

        mail_ids = data[0].split()
        print(f"[DUMP] Total email dalam window: {len(mail_ids)}")

        scan_ids = mail_ids[-max_emails:] if len(mail_ids) > max_emails else mail_ids

        for mid in reversed(scan_ids):
            status, msg_data = mail.fetch(mid, "(RFC822)")
            if status != "OK" or not msg_data:
                continue
            if not msg_data[0] or not isinstance(msg_data[0], tuple):
                continue

            try:
                msg = email.message_from_bytes(msg_data[0][1])
            except Exception:
                continue

            to_addrs = _extract_address_list(msg, ("To",))
            cc_addrs = _extract_address_list(msg, ("Cc",))
            delivered = _extract_address_list(msg, ("Delivered-To",))
            forwarded = _extract_address_list(
                msg, ("X-Forwarded-To", "X-Original-To")
            )
            from_addrs = _extract_address_list(msg, ("From",))

            body = _get_body(msg)
            digits = _get_all_digits(body)
            snippet = _extract_otp_context(body, digits[0]) if digits else ""

            dt = _parse_date(msg)
            date_str = dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "?"

            emails.append({
                "seq": mid.decode(),
                "date": date_str,
                "from": from_addrs,
                "to": to_addrs,
                "cc": cc_addrs,
                "delivered_to": delivered,
                "forwarded": forwarded,
                "subject": _decode_header_value(msg.get("Subject", ""))[:100],
                "digits": digits,
                "snippet": snippet[:160],
            })

    except Exception as e:
        print(f"[DUMP] Error: {e}")
    finally:
        if mail:
            try:
                mail.logout()
            except Exception:
                pass

    return emails


def print_emails_dump(emails: list[dict], target: str = None):
    target_lower = target.lower() if target else None
    print("\n" + "=" * 100)
    print(f"DUMP EMAIL ({len(emails)} email)")
    if target:
        print(f"Target To: {target}")
    print("=" * 100)

    for i, e in enumerate(emails, 1):
        is_match = ""
        if target_lower:
            if target_lower in e["to"]:
                is_match = "  ← ✅ MATCH To:"
            elif target_lower in e["delivered_to"] or target_lower in e["forwarded"]:
                is_match = "  ← ⚠️ MATCH di header lain (bukan To:)"

        print(f"\n[{i}] seq={e['seq']} | {e['date']}{is_match}")
        print(f"    From        : {e['from']}")
        print(f"    To          : {e['to']}")
        if e["cc"]:
            print(f"    Cc          : {e['cc']}")
        if e["delivered_to"]:
            print(f"    Delivered-To: {e['delivered_to']}")
        if e["forwarded"]:
            print(f"    X-Forwarded : {e['forwarded']}")
        print(f"    Subject     : {e['subject']}")
        print(f"    Digits      : {e['digits']}")
        if e["snippet"]:
            print(f"    Snippet     : ...{e['snippet']}...")

    print("\n" + "=" * 100)


# ============================================================
# FETCH OTP
# ============================================================
def fetch_verification_code(target_email: str,
                             imap_server: str, imap_port: int,
                             imap_user: str, imap_password: str,
                             folder: str = "INBOX",
                             since_seconds: int = 600,
                             debug: bool = True) -> str | None:
    target = target_email.strip().lower()

    try:
        mail = imaplib.IMAP4_SSL(imap_server, imap_port, timeout=15)
        mail.login(imap_user, imap_password)
        mail.select(folder)

        since = time.strftime(
            "%d-%b-%Y", time.gmtime(time.time() - since_seconds)
        )
        status, data = mail.search(None, f'(SINCE "{since}")')
        if status != "OK" or not data or not data[0]:
            mail.logout()
            return None

        mail_ids = data[0].split()
        if not mail_ids:
            mail.logout()
            return None

        if debug:
            print(f"[IMAP] Scan {len(mail_ids)} email, cari To: {target}")

        for mid in reversed(mail_ids):
            status, msg_data = mail.fetch(mid, "(RFC822)")
            if status != "OK" or not msg_data:
                continue
            if not msg_data[0] or not isinstance(msg_data[0], tuple):
                continue

            try:
                msg = email.message_from_bytes(msg_data[0][1])
            except Exception:
                continue

            to_addrs = _extract_address_list(msg, headers=("To",))
            if not to_addrs:
                to_addrs = _extract_address_list(
                    msg, headers=("Delivered-To", "X-Forwarded-To",
                                  "X-Original-To")
                )

            if target not in to_addrs:
                if debug:
                    subject = _decode_header_value(msg.get("Subject", ""))[:60]
                    dt = _parse_date(msg)
                    date_str = dt.strftime("%m-%d %H:%M:%S") if dt else "?"
                    print(f"[IMAP]   skip | To={to_addrs} | "
                          f"{date_str} | subj={subject}")
                continue

            body = _get_body(msg)
            code = _extract_otp_smart(body)

            if code:
                subject = _decode_header_value(msg.get("Subject", ""))
                dt = _parse_date(msg)
                date_str = dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "?"

                idx = body.find(code)
                if idx >= 0:
                    before = body[max(0, idx-100):idx].replace("\n", " ")
                    after = body[idx+len(code):idx+len(code)+100].replace("\n", " ")
                    before = re.sub(r"\s+", " ", before).strip()
                    after = re.sub(r"\s+", " ", after).strip()
                else:
                    before = after = ""

                print(f"[IMAP] ✓ MATCH untuk {target}")
                print(f"[IMAP]   To      : {to_addrs}")
                print(f"[IMAP]   Date    : {date_str}")
                print(f"[IMAP]   Subject : {subject[:80]}")
                print(f"[IMAP]   Code    : {code}")
                print(f"[IMAP]   Context : ...{before[-80:]} [{code}] {after[:80]}...")

                mail.logout()
                return code
            else:
                if debug:
                    print(f"[IMAP]   To match tapi TIDAK ada 6-digit di body")

        mail.logout()
        return None
    except Exception as e:
        print(f"[IMAP] Error fetch: {e}")
        return None


# ============================================================
# FACTORY: Buat IMAPListener instance  # [FIX] folders
# ============================================================
def create_listener(imap_server: str, imap_port: int,
                     imap_user: str, imap_password: str,
                     folders=None,
                     folder: str = None,
                     poll_interval: float = 2.0):
    """
    Buat IMAPListener multi-folder.

    Backward-compat: kalau caller masih pakai `folder=` (string),
    otomatis di-wrap jadi list satu-elemen.
    """
    from imap_listener import IMAPListener, DEFAULT_FOLDERS

    if folders is None:
        if folder:
            folders = (folder,)
        else:
            folders = DEFAULT_FOLDERS

    return IMAPListener(
        imap_server=imap_server,
        imap_port=imap_port,
        imap_user=imap_user,
        imap_password=imap_password,
        folders=folders,
        poll_interval=poll_interval,
    )


def wait_for_verification_code(target_email: str,
                                imap_server: str, imap_port: int,
                                imap_user: str, imap_password: str,
                                folder: str = "INBOX",
                                timeout: int = 300,
                                interval: int = 5,
                                since_seconds: int = 600) -> str:
    start = time.time()
    attempt = 0
    while time.time() - start < timeout:
        attempt += 1
        print(f"\n[IMAP] Percobaan {attempt} "
              f"(elapsed {int(time.time() - start)}s/{timeout}s)")
        code = fetch_verification_code(
            target_email, imap_server, imap_port,
            imap_user, imap_password, folder, since_seconds,
        )
        if code:
            return code
        time.sleep(interval)

    raise TimeoutError(
        f"OTP untuk {target_email} tidak ditemukan dalam {timeout}s."
    )