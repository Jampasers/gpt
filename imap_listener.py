"""
imap_listener.py — IMAP listener real-time untuk OTP.
============================================================
Scan multiple folder (INBOX + Spam + Junk + Bulk).
Hanya proses email BARU (UID > baseline per folder).
Fallback ke scan langsung kalau timeout.

Catatan: wait_for_otp() tetap sync (blocking) supaya aman dipanggil
dari thread. Caller async WAJIB pakai:
    code = await asyncio.to_thread(listener.wait_for_otp, email, timeout)
"""
import email
import imaplib
import re
import threading
import time
from collections import defaultdict
from datetime import datetime
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime


DEFAULT_FOLDERS = ("INBOX", "[Gmail]/Spam", "Junk", "Bulk")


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


def _extract_otp_smart(body: str) -> str | None:
    """Ambil 6-digit OTP — prioritas dekat kata kunci, fallback digit terakhir."""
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
# IMAP LISTENER
# ============================================================
class IMAPListener:
    """IMAP listener multi-folder yang hanya memproses email BARU."""

    def __init__(self, imap_server: str, imap_port: int,
                 imap_user: str, imap_password: str,
                 folders=None, poll_interval: float = 2.0):
        self.imap_server = imap_server
        self.imap_port = imap_port
        self.imap_user = imap_user
        self.imap_password = imap_password
        self.folders = tuple(folders) if folders else DEFAULT_FOLDERS
        self.poll_interval = poll_interval

        self._mail: imaplib.IMAP4_SSL | None = None
        self._baseline_uids: dict[str, int] = {}
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()

        self._otp_cache: dict[str, list[str]] = defaultdict(list)
        self._processed: set[tuple[str, int]] = set()
        self._on_otp_callback = None

    # ---------- CONNECT ----------
    def _connect(self) -> None:
        if self._mail:
            try:
                self._mail.logout()
            except Exception:
                pass
        imaplib._MAXLINE = 10_000_000
        self._mail = imaplib.IMAP4_SSL(
            self.imap_server, self.imap_port, timeout=30
        )
        self._mail.login(self.imap_user, self.imap_password)

    def _select(self, folder: str) -> bool:
        try:
            status, _ = self._mail.select(f'"{folder}"')
            return status == "OK"
        except Exception:
            return False

    def _get_max_uid(self, folder: str) -> int:
        if not self._select(folder):
            return 0
        status, data = self._mail.uid("search", None, "ALL")
        if status != "OK" or not data or not data[0]:
            return 0
        uids = data[0].split()
        return int(uids[-1]) if uids else 0

    # ---------- LIFECYCLE ----------
    def start(self, on_otp=None) -> dict[str, int]:
        self._connect()
        for folder in self.folders:
            self._baseline_uids[folder] = self._get_max_uid(folder)
        self._on_otp_callback = on_otp
        self._stop_event.clear()

        print(f"[IMAP-LISTEN] Mulai listen. Folders: {list(self.folders)}")
        print(f"[IMAP-LISTEN] Baseline UID: {self._baseline_uids}")
        print(f"[IMAP-LISTEN] Poll interval: {self.poll_interval}s")

        self._thread = threading.Thread(
            target=self._listen_loop, daemon=True
        )
        self._thread.start()
        return dict(self._baseline_uids)

    def stop(self) -> None:
        print("[IMAP-LISTEN] Stop listener...")
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None
        if self._mail:
            try:
                self._mail.logout()
            except Exception:
                pass
            self._mail = None

    # ---------- LISTEN LOOP ----------
    def _listen_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._poll_all_folders()
            except Exception as e:
                print(f"[IMAP-LISTEN] Error poll: {e} — reconnect 5s...")
                time.sleep(5)
                try:
                    self._connect()
                except Exception as e2:
                    print(f"[IMAP-LISTEN] Reconnect gagal: {e2}")
                    time.sleep(10)
                    continue
            self._stop_event.wait(self.poll_interval)

    def _poll_all_folders(self) -> None:
        if not self._mail:
            return
        for folder in self.folders:
            try:
                self._poll_folder(folder)
            except Exception as e:
                print(f"[IMAP-LISTEN] poll error di '{folder}': {e}")

    def _poll_folder(self, folder: str) -> None:
        if not self._select(folder):
            return
        status, data = self._mail.uid("search", None, "ALL")
        if status != "OK" or not data or not data[0]:
            return
        uids = data[0].split()
        if not uids:
            return

        baseline = self._baseline_uids.get(folder, 0)
        new_uids = [
            int(u) for u in uids
            if int(u) > baseline and (folder, int(u)) not in self._processed
        ]
        if not new_uids:
            return

        print(f"[IMAP-LISTEN] {len(new_uids)} email baru di '{folder}'")
        for uid in new_uids:
            try:
                self._process_email(folder, uid)
            except Exception as e:
                print(f"[IMAP-LISTEN] Error {folder}/{uid}: {e}")
            finally:
                with self._lock:
                    self._processed.add((folder, uid))

    def _process_email(self, folder: str, uid: int) -> None:
        status, msg_data = self._mail.uid("fetch", str(uid), "(RFC822)")
        if status != "OK" or not msg_data:
            return
        if not msg_data[0] or not isinstance(msg_data[0], tuple):
            return
        try:
            msg = email.message_from_bytes(msg_data[0][1])
        except Exception:
            return

        to_addrs = _extract_address_list(msg, ("To",))
        if not to_addrs:
            to_addrs = _extract_address_list(
                msg, ("Delivered-To", "X-Forwarded-To", "X-Original-To")
            )

        body = _get_body(msg)
        code = _extract_otp_smart(body)
        if not code:
            return

        subject = _decode_header_value(msg.get("Subject", ""))
        try:
            dt = parsedate_to_datetime(msg.get("Date", ""))
            date_str = dt.strftime("%H:%M:%S")
        except Exception:
            date_str = "?"

        for addr in to_addrs:
            with self._lock:
                self._otp_cache[addr].append(code)
            print(f"[IMAP-LISTEN] ✓ OTP untuk {addr}: {code} "
                  f"({date_str}, {folder}, subj: {subject[:50]})")
            if self._on_otp_callback:
                try:
                    self._on_otp_callback(addr, code)
                except Exception as e:
                    print(f"[IMAP-LISTEN] Callback error: {e}")

    # ---------- FALLBACK SCAN ----------
    def fetch_otp_fallback(self, target_email: str,
                            since_seconds: int = 600) -> str | None:
        """Scan semua folder untuk email OTP terbaru ke target_email."""
        target = target_email.strip().lower()

        try:
            mail = imaplib.IMAP4_SSL(
                self.imap_server, self.imap_port, timeout=30
            )
            mail.login(self.imap_user, self.imap_password)
        except Exception as e:
            print(f"[IMAP-FALLBACK] Gagal connect: {e}")
            return None

        since = time.strftime(
            "%d-%b-%Y", time.gmtime(time.time() - since_seconds)
        )

        try:
            for folder in self.folders:
                try:
                    status, _ = mail.select(f'"{folder}"')
                    if status != "OK":
                        continue
                except Exception:
                    continue

                status, data = mail.search(None, f'(SINCE "{since}")')
                if status != "OK" or not data or not data[0]:
                    continue

                mail_ids = data[0].split()
                if not mail_ids:
                    continue

                print(f"[IMAP-FALLBACK] Scan {len(mail_ids)} email "
                      f"di '{folder}' untuk {target}")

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

                    to_addrs = _extract_address_list(msg, ("To",))
                    if not to_addrs:
                        to_addrs = _extract_address_list(
                            msg, ("Delivered-To", "X-Forwarded-To",
                                  "X-Original-To")
                        )
                    if target not in to_addrs:
                        continue

                    body = _get_body(msg)
                    code = _extract_otp_smart(body)
                    if code:
                        subject = _decode_header_value(
                            msg.get("Subject", "")
                        )
                        print(f"[IMAP-FALLBACK] ✓ OTP untuk {target}: "
                              f"{code} ({folder}, subj: {subject[:50]})")
                        return code

            print(f"[IMAP-FALLBACK] Tidak ada OTP untuk {target}")
            return None
        finally:
            try:
                mail.logout()
            except Exception:
                pass

    # ---------- WAIT FOR OTP ----------
    def wait_for_otp(self, target_email: str,
                     timeout: int = 180,
                     check_interval: float = 0.5) -> str:
        """
        Tunggu OTP. SYNC — caller async WAJIB pakai asyncio.to_thread.

        Contoh:
            code = await asyncio.to_thread(
                listener.wait_for_otp, email, config.OTP_TIMEOUT
            )
        """
        target = target_email.strip().lower()
        start = time.time()

        while time.time() - start < timeout:
            with self._lock:
                codes = self._otp_cache.get(target, [])
                if codes:
                    code = codes.pop(0)
                    if not self._otp_cache.get(target):
                        self._otp_cache.pop(target, None)
                    return code

            if self._stop_event.is_set():
                raise RuntimeError("Listener sudah di-stop")
            time.sleep(check_interval)

        print(f"[IMAP-LISTEN] Timeout tunggu OTP, coba fallback scan...")
        fallback_code = self.fetch_otp_fallback(target, since_seconds=600)
        if fallback_code:
            return fallback_code

        raise TimeoutError(
            f"OTP untuk {target} tidak ditemukan dalam {timeout}s "
            f"(sudah coba fallback scan)"
        )

    # ---------- STATS ----------
    def stats(self) -> dict:
        with self._lock:
            return {
                "baseline_uids": dict(self._baseline_uids),
                "processed_count": len(self._processed),
                "pending_otp": {
                    k: len(v) for k, v in self._otp_cache.items()
                },
                "running": (
                    self._thread is not None and self._thread.is_alive()
                ),
            }