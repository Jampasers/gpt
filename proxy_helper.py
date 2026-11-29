"""proxy_helper.py — Random proxy + validasi + override per-job.

Format yang didukung (per baris, komentar pakai #):
  1. ip:port                          → auto http://
  2. ip:port:user:pass                → auto http://user:pass@ip:port
  3. scheme://ip:port                 → apa adanya
  4. scheme://user:pass@ip:port       → apa adanya
  5. scheme://ip:port:user:pass       → dinormalisasi

OVERRIDE per-job:
  Kalau user kirim proxy di payload, api/jobs.py panggil set_proxy_override(proxy).
  Semua pick_random_proxy() return override tsb. ContextVar → aman untuk concurrent.
"""
import contextvars
import os
import random
import time
import urllib.parse

import requests


PROXY_FILE = "proxies.txt"


# ============================================================
# OVERRIDE PER-JOB (ContextVar)
# ============================================================
_proxy_override: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "proxy_override", default=None
)


def set_proxy_override(proxy_url: str | None):
    _proxy_override.set(proxy_url)


def get_proxy_override() -> str | None:
    return _proxy_override.get()


def is_proxy_enabled() -> bool:
    """
    True kalau proxy boleh dipakai:
      - override aktif (user kirim proxy) → True
      - PROXY_DISABLE=False → True
      - selain itu → False
    """
    if get_proxy_override():
        return True
    try:
        from config import config
        return not config.PROXY_DISABLE
    except Exception:
        return True


# ============================================================
# PARSE / NORMALIZE
# ============================================================
def _normalize_proxy_line(line: str) -> str | None:
    p = line.strip()
    if not p or p.startswith("#"):
        return None

    if "://" in p:
        scheme, rest = p.split("://", 1)
        if "@" in rest:
            return p
        parts = rest.split(":", 3)
        if len(parts) == 4:
            ip, port, user, pw = parts
            if ip and port.isdigit():
                user_enc = urllib.parse.quote(user, safe="")
                pw_enc = urllib.parse.quote(pw, safe="")
                return f"{scheme}://{user_enc}:{pw_enc}@{ip}:{port}"
        return p

    colon_count = p.count(":")
    if colon_count == 1:
        return f"http://{p}"
    if colon_count >= 3:
        parts = p.split(":", 3)
        ip, port, user, pw = parts
        if not ip or not port.isdigit():
            return None
        user_enc = urllib.parse.quote(user, safe="")
        pw_enc = urllib.parse.quote(pw, safe="")
        return f"http://{user_enc}:{pw_enc}@{ip}:{port}"
    return None


def load_proxies(path: str = None) -> list[str]:
    path = path or PROXY_FILE
    if not os.path.exists(path):
        return []
    proxies = []
    skipped = 0
    with open(path, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            normalized = _normalize_proxy_line(line)
            if normalized:
                proxies.append(normalized)
            elif line.strip() and not line.strip().startswith("#"):
                skipped += 1
                print(f"[PROXY] skip line {lineno}: {line.strip()[:60]!r}")
    if skipped:
        print(f"[PROXY] {skipped} baris invalid di-skip")
    return proxies


# ============================================================
# PICK
# ============================================================
def pick_random_proxy(path: str = None) -> str | None:
    """
    Urutan: override → random dari proxies.txt → config.PROXY
    """
    ov = get_proxy_override()
    if ov:
        return ov
    proxies = load_proxies(path)
    if proxies:
        return random.choice(proxies)
    try:
        from config import config
        if config.PROXY:
            return config.PROXY
    except Exception:
        pass
    return None


# ============================================================
# ADAPTER
# ============================================================
def playwright_proxy(proxy_url: str | None) -> dict | None:
    if not proxy_url:
        return None
    try:
        u = urllib.parse.urlparse(proxy_url)
        if not u.hostname or not u.port:
            return None
        proxy = {"server": f"{u.scheme}://{u.hostname}:{u.port}"}
        if u.username:
            proxy["username"] = urllib.parse.unquote(u.username)
        if u.password:
            proxy["password"] = urllib.parse.unquote(u.password)
        return proxy
    except Exception:
        return None


def requests_proxy(proxy_url: str | None) -> dict | None:
    if not proxy_url:
        return None
    return {"http": proxy_url, "https": proxy_url}


def mask_proxy(proxy_url: str | None) -> str:
    if not proxy_url:
        return "(direct)"
    try:
        u = urllib.parse.urlparse(proxy_url)
        host = u.hostname or "?"
        port = f":{u.port}" if u.port else ""
        auth = "***@" if u.username else ""
        return f"{u.scheme}://{auth}{host}{port}"
    except Exception:
        return proxy_url


# ============================================================
# VALIDATE
# ============================================================
def validate_proxy(proxy_url: str,
                    timeout: int = 8,
                    max_latency_ms: int = 500) -> dict:
    """
    Test proxy: connect + ukur latency + return exit IP.

    Return:
        {"ok": bool, "latency_ms": int|None, "exit_ip": str|None,
         "error": str|None, "reason": "ok"|"invalid"|"proxy_error"|"timeout"|"http_error"|"latency_too_high"}
    """
    if not proxy_url or not proxy_url.strip():
        return {"ok": False, "latency_ms": None, "exit_ip": None,
                "error": "empty proxy", "reason": "invalid"}

    normalized = _normalize_proxy_line(proxy_url)
    if normalized:
        proxy_url = normalized

    try:
        u = urllib.parse.urlparse(proxy_url)
        if not u.hostname or not u.port:
            return {"ok": False, "latency_ms": None, "exit_ip": None,
                    "error": f"invalid URL: {mask_proxy(proxy_url)}",
                    "reason": "invalid"}
    except Exception as e:
        return {"ok": False, "latency_ms": None, "exit_ip": None,
                "error": f"parse error: {e}", "reason": "invalid"}

    start = time.time()
    try:
        r = requests.get(
            "https://api.ipify.org?format=json",
            proxies=requests_proxy(proxy_url),
            timeout=timeout,
        )
        latency_ms = int((time.time() - start) * 1000)

        if r.status_code != 200:
            return {"ok": False, "latency_ms": latency_ms, "exit_ip": None,
                    "error": f"ipify HTTP {r.status_code}", "reason": "http_error"}

        try:
            exit_ip = r.json().get("ip")
        except Exception:
            exit_ip = None

        if latency_ms > max_latency_ms:
            return {"ok": False, "latency_ms": latency_ms, "exit_ip": exit_ip,
                    "error": f"latency {latency_ms}ms > {max_latency_ms}ms",
                    "reason": "latency_too_high"}

        return {"ok": True, "latency_ms": latency_ms, "exit_ip": exit_ip,
                "error": None, "reason": "ok"}

    except requests.exceptions.ProxyError as e:
        return {"ok": False, "latency_ms": None, "exit_ip": None,
                "error": f"ProxyError: {str(e)[:150]}", "reason": "proxy_error"}
    except requests.exceptions.ConnectTimeout:
        return {"ok": False, "latency_ms": None, "exit_ip": None,
                "error": f"ConnectTimeout ({timeout}s)", "reason": "timeout"}
    except requests.exceptions.ReadTimeout:
        return {"ok": False, "latency_ms": None, "exit_ip": None,
                "error": f"ReadTimeout ({timeout}s)", "reason": "timeout"}
    except Exception as e:
        return {"ok": False, "latency_ms": None, "exit_ip": None,
                "error": f"{type(e).__name__}: {str(e)[:150]}", "reason": "error"}