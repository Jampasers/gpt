"""
test_proxies.py — Test semua proxy di proxies.txt + tampilkan lokasi.

Usage:
    python test_proxies.py
    python test_proxies.py --proxy-file proxies2.txt
    python test_proxies.py --timeout 15
    python test_proxies.py --no-geo      # skip geolocation lookup
    python test_proxies.py --export      # simpan proxy yang OK ke proxies_ok.txt

Limit ip-api.com:
    - 45 request/menit (free tier) → script ini otomatis delay 1.4s antar geo
    - Kalau kena limit, otomatis fallback ke ipinfo.io
"""
import argparse
import sys
import time

import requests

from proxy_helper import load_proxies, requests_proxy, mask_proxy


# ============================================================
# GEOLOCATION
# ============================================================
GEO_APIS = [
    # (name, url_template, parser)
    (
        "ip-api.com",
        "http://ip-api.com/json/{ip}?fields=status,country,countryCode,"
        "regionName,city,isp,org,as,query",
        lambda j: {
            "ok": j.get("status") == "success",
            "ip": j.get("query"),
            "country": j.get("country"),
            "country_code": j.get("countryCode"),
            "region": j.get("regionName"),
            "city": j.get("city"),
            "isp": j.get("isp"),
            "org": j.get("org"),
            "asn": j.get("as"),
        } if isinstance(j, dict) else {"ok": False},
    ),
    (
        "ipinfo.io",
        "https://ipinfo.io/{ip}/json",
        lambda j: {
            "ok": bool(j.get("ip")),
            "ip": j.get("ip"),
            "country": j.get("country"),
            "country_code": j.get("country"),
            "region": j.get("region"),
            "city": j.get("city"),
            "isp": j.get("org"),
            "org": j.get("org"),
            "asn": j.get("org"),
        } if isinstance(j, dict) else {"ok": False},
    ),
]


def _flag(code: str | None) -> str:
    """Country code → emoji flag."""
    if not code or len(code) != 2:
        return ""
    try:
        return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code.upper())
    except Exception:
        return ""


def geo_lookup(ip: str, timeout: int = 10) -> dict:
    """Lookup geo info untuk IP. Coba ip-api.com, fallback ipinfo.io."""
    for name, url_tpl, parser in GEO_APIS:
        try:
            r = requests.get(url_tpl.format(ip=ip), timeout=timeout)
            if r.status_code == 200:
                data = parser(r.json())
                if data.get("ok"):
                    data["source"] = name
                    return data
        except Exception:
            continue
    return {"ok": False, "source": None}


def fmt_location(geo: dict) -> str:
    """Format lokasi jadi string 1 baris."""
    if not geo.get("ok"):
        return "(geo lookup failed)"
    parts = []
    flag = _flag(geo.get("country_code"))
    country = geo.get("country") or "?"
    if flag:
        parts.append(f"{flag} {country}")
    else:
        parts.append(country)
    region = geo.get("region")
    city = geo.get("city")
    if city:
        parts.append(city)
    elif region:
        parts.append(region)
    loc = ", ".join(parts)
    isp = geo.get("isp") or geo.get("org")
    if isp:
        loc += f" | {isp}"
    return loc


# ============================================================
# PROXY TEST
# ============================================================
def test_one_proxy(proxy_url: str, timeout: int = 15,
                   check_geo: bool = True) -> dict:
    """
    Test satu proxy:
      1. Cek bisa connect → ambil exit IP
      2. Kalau check_geo → lookup lokasi dari exit IP
    Return dict hasil.
    """
    result = {
        "proxy": proxy_url,
        "ok": False,
        "exit_ip": None,
        "latency_ms": None,
        "error": None,
        "geo": None,
    }

    start = time.time()
    try:
        r = requests.get(
            "https://api.ipify.org?format=json",
            proxies=requests_proxy(proxy_url),
            timeout=timeout,
        )
        latency_ms = int((time.time() - start) * 1000)
        if r.status_code != 200:
            result["error"] = f"ipify HTTP {r.status_code}"
            return result
        ip = r.json().get("ip")
        if not ip:
            result["error"] = "ipify no ip"
            return result
        result["ok"] = True
        result["exit_ip"] = ip
        result["latency_ms"] = latency_ms
    except requests.exceptions.ProxyError as e:
        result["error"] = f"ProxyError: {str(e)[:80]}"
        return result
    except requests.exceptions.ConnectTimeout:
        result["error"] = "ConnectTimeout"
        return result
    except requests.exceptions.ReadTimeout:
        result["error"] = "ReadTimeout"
        return result
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {str(e)[:80]}"
        return result

    # Geo lookup
    if check_geo and result["exit_ip"]:
        time.sleep(1.4)  # rate limit ip-api.com (45 req/menit)
        geo = geo_lookup(result["exit_ip"], timeout=timeout)
        result["geo"] = geo

    return result


# ============================================================
# PRINTER
# ============================================================
def print_result(idx: int, total: int, r: dict):
    """Print hasil 1 proxy, format rapi."""
    print(f"\n[{idx}/{total}] {mask_proxy(r['proxy'])}")

    if not r["ok"]:
        print(f"  ✗ {r['error']}")
        return

    print(f"  ✓ Exit IP  : {r['exit_ip']}")
    print(f"  ✓ Latency  : {r['latency_ms']} ms")

    geo = r.get("geo") or {}
    if geo.get("ok"):
        flag = _flag(geo.get("country_code"))
        country = geo.get("country") or "?"
        region = geo.get("region") or "-"
        city = geo.get("city") or "-"
        isp = geo.get("isp") or geo.get("org") or "-"
        asn = geo.get("asn") or "-"

        print(f"  ✓ Lokasi   : {flag} {country} | {region} | {city}")
        print(f"  ✓ ISP/Org  : {isp}")
        print(f"  ✓ ASN      : {asn}")
        print(f"  ✓ Source   : {geo.get('source')}")
    elif geo:
        print(f"  ⚠️  Lokasi   : geo lookup failed")
    else:
        print(f"  ℹ️  Lokasi   : (skipped)")


def print_summary(results: list[dict]):
    """Print ringkasan semua hasil."""
    total = len(results)
    ok = [r for r in results if r["ok"]]
    fail = [r for r in results if not r["ok"]]

    print("\n" + "=" * 70)
    print(f"RINGKASAN PROXY TEST")
    print("=" * 70)
    print(f"Total  : {total}")
    print(f"OK     : {len(ok)} ({len(ok)/total*100:.0f}%)" if total else "OK: 0")
    print(f"Failed : {len(fail)}")

    if ok:
        print(f"\n--- PROXY OK (sorted by latency) ---")
        ok_sorted = sorted(ok, key=lambda x: x["latency_ms"] or 99999)
        for r in ok_sorted:
            geo = r.get("geo") or {}
            flag = _flag(geo.get("country_code")) if geo.get("ok") else " "
            country = (geo.get("country") or "?")[:20] if geo.get("ok") else "-"
            city = (geo.get("city") or "-")[:15] if geo.get("ok") else "-"
            isp = (geo.get("isp") or geo.get("org") or "-")[:25] if geo.get("ok") else "-"
            print(
                f"  {r['latency_ms']:>5}ms  "
                f"{flag} {country:20} "
                f"{city:15} "
                f"{isp:25} "
                f"{mask_proxy(r['proxy'])}"
            )

    # Group by country
    if ok:
        from collections import Counter
        countries = Counter()
        for r in ok:
            geo = r.get("geo") or {}
            if geo.get("ok"):
                cc = geo.get("country_code") or "?"
                countries[cc] += 1
        if countries:
            print(f"\n--- DISTRIBUSI NEGARA ---")
            for cc, n in countries.most_common():
                flag = _flag(cc)
                print(f"  {flag} {cc}: {n} proxy")

    if fail:
        print(f"\n--- PROXY FAILED ---")
        for r in fail:
            print(f"  ✗ {mask_proxy(r['proxy']):50} → {r['error']}")

    print("=" * 70)


# ============================================================
# EXPORT
# ============================================================
def export_ok_proxies(results: list[dict], path: str = "proxies_ok.txt"):
    """Simpan proxy yang OK ke file."""
    ok = [r for r in results if r["ok"]]
    if not ok:
        print(f"[EXPORT] Tidak ada proxy OK untuk disimpan")
        return

    with open(path, "w", encoding="utf-8") as f:
        f.write("# Proxy OK — hasil test_proxies.py\n")
        f.write(f"# Total: {len(ok)} proxy\n\n")
        for r in sorted(ok, key=lambda x: x["latency_ms"] or 99999):
            geo = r.get("geo") or {}
            cc = geo.get("country_code") or "??"
            latency = r["latency_ms"]
            f.write(f"# {cc} | {latency}ms | {r['exit_ip']}\n")
            f.write(f"{r['proxy']}\n")

    print(f"\n[EXPORT] ✓ {len(ok)} proxy OK disimpan ke: {path}")


# ============================================================
# MAIN
# ============================================================
def main():
    parser = argparse.ArgumentParser(description="Test proxies + show location")
    parser.add_argument("--proxy-file", default="proxies.txt",
                        help="Path file proxy (default: proxies.txt)")
    parser.add_argument("--timeout", type=int, default=15,
                        help="Timeout per request (detik, default: 15)")
    parser.add_argument("--no-geo", action="store_true",
                        help="Skip geolocation lookup (lebih cepat)")
    parser.add_argument("--export", action="store_true",
                        help="Simpan proxy OK ke proxies_ok.txt")
    parser.add_argument("--export-path", default="proxies_ok.txt",
                        help="Path output export (default: proxies_ok.txt)")
    parser.add_argument("--continue-on-fail", action="store_true", default=True,
                        help="Lanjut test walau ada yang fail (default: True)")
    args = parser.parse_args()

    proxies = load_proxies(args.proxy_file)
    if not proxies:
        print(f"✗ Tidak ada proxy valid di '{args.proxy_file}'")
        print(f"  Format: ip:port:user:pass  atau  http://user:pass@ip:port")
        sys.exit(1)

    print("=" * 70)
    print(f"TEST PROXY — {len(proxies)} proxy")
    print(f"File    : {args.proxy_file}")
    print(f"Timeout : {args.timeout}s per proxy")
    print(f"Geo     : {'skip' if args.no_geo else 'ip-api.com (fallback ipinfo.io)'}")
    if not args.no_geo:
        print(f"Est.    : ~{len(proxies) * 3}s (dengan geo lookup)")
    print("=" * 70)

    results = []
    for i, p in enumerate(proxies, 1):
        r = test_one_proxy(
            p,
            timeout=args.timeout,
            check_geo=not args.no_geo,
        )
        results.append(r)
        print_result(i, len(proxies), r)

    print_summary(results)

    if args.export:
        export_ok_proxies(results, path=args.export_path)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n[!] Dibatalkan oleh user")
        sys.exit(130)