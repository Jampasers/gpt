"""proxy_helper.py — Random proxy dari proxies.txt.

Format yang didukung (per baris, komentar pakai #):

  1. ip:port                          → auto http://
  2. ip:port:user:pass                → auto http://user:pass@ip:port
  3. scheme://ip:port                 → apa adanya
  4. scheme://user:pass@ip:port       → apa adanya
  5. scheme://ip:port:user:pass       → dinormalisasi ke scheme://user:pass@ip:port

Password boleh mengandung ':' — split dibatasi maxsplit=3.
Password yang mengandung '@', '#', '?', '&', '%', '/' akan di-URL-encode otomatis.
"""
import os
import random
import urllib.parse

PROXY_FILE = "proxies.txt"


def _normalize_proxy_line(line: str) -> str | None:
    """Normalize satu baris proxy ke format URL. Return None kalau invalid."""
    p = line.strip()
    if not p or p.startswith("#"):
        return None

    # --- Case dengan scheme (http://, socks5://, dst) ---
    if "://" in p:
        scheme, rest = p.split("://", 1)

        # Sudah format URL standard (ada @ di rest) → pakai apa adanya
        if "@" in rest:
            return p

        # Cek pattern ip:port:user:pass di belakang scheme
        parts = rest.split(":", 3)
        if len(parts) == 4:
            ip, port, user, pw = parts
            if ip and port.isdigit():
                user_enc = urllib.parse.quote(user, safe="")
                pw_enc = urllib.parse.quote(pw, safe="")
                return f"{scheme}://{user_enc}:{pw_enc}@{ip}:{port}"

        # Format lain → return apa adanya (biar playwright/requests yang validasi)
        return p

    # --- Case tanpa scheme ---
    colon_count = p.count(":")

    # ip:port (no auth)
    if colon_count == 1:
        return f"http://{p}"

    # ip:port:user:pass (password boleh ada ':')
    if colon_count >= 3:
        parts = p.split(":", 3)
        ip, port, user, pw = parts
        if not ip or not port.isdigit():
            return None
        user_enc = urllib.parse.quote(user, safe="")
        pw_enc = urllib.parse.quote(pw, safe="")
        return f"http://{user_enc}:{pw_enc}@{ip}:{port}"

    # 0 atau 2 colon — ambigu / invalid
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


def add_proxy(proxy: str, path: str = None) -> bool:
    path = path or PROXY_FILE
    with open(path, "a+", encoding="utf-8") as f:
        f.seek(0)
        if proxy in {line.rstrip("\r\n") for line in f}:
            return False
        f.seek(0, os.SEEK_END)
        if f.tell():
            f.seek(f.tell() - 1)
            if f.read(1) != "\n":
                f.write("\n")
        f.write(proxy + "\n")
    return True


def delete_proxy(proxy: str, path: str = None) -> bool:
    path = path or PROXY_FILE
    if not os.path.exists(path):
        return False
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()
    updated = [line for line in lines if line.rstrip("\r\n") != proxy]
    if len(updated) == len(lines):
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(updated)
    return True


def pick_random_proxy(path: str = None) -> str | None:
    proxies = load_proxies(path)
    if not proxies:
        return None
    return random.choice(proxies)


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