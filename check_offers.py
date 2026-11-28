"""check_offers.py — Cek offer dari semua token di tokens.json.

Usage:
    python check_offers.py                         # random proxy dari proxies.txt
    python check_offers.py john                    # filter email
    python check_offers.py --no-proxy              # bypass proxy
    python check_offers.py --proxy http://u:p@h:p  # satu proxy fixed
    python check_offers.py --proxy-file proxies2.txt
"""
import argparse
import sys

from protocol_checker import (
    check_offer_batch,
    print_protocol_results,
)
from proxy_helper import pick_random_proxy, load_proxies
from offer_logger import log_offer_check, get_offer_stats
from token_store import filter_tokens


def main():
    parser = argparse.ArgumentParser(description="Cek offer via protokol murni")
    parser.add_argument("filter", nargs="?", default="", help="Filter email (substring)")
    parser.add_argument("--proxy", default=None,
                        help="Proxy URL tunggal (http://user:pass@host:port)")
    parser.add_argument("--proxy-file", default=None,
                        help="Path file proxy (default: proxies.txt)")
    parser.add_argument("--no-proxy", action="store_true",
                        help="Bypass proxy, koneksi direct")
    parser.add_argument("--no-log", action="store_true",
                        help="Jangan log hasil ke output/offer_checks.*")
    args = parser.parse_args()

    # Resolve proxy strategy
    if args.no_proxy:
        proxy_mode = "direct"
        chosen_proxy = None
    elif args.proxy:
        proxy_mode = f"fixed {args.proxy}"
        chosen_proxy = args.proxy
    else:
        pf = args.proxy_file or "proxies.txt"
        available = load_proxies(pf)
        proxy_mode = f"random from {pf} ({len(available)} proxy)"
        chosen_proxy = None  # biar protocol_checker ambil random per akun

    tokens = filter_tokens(args.filter)
    if not tokens:
        print(f"✗ Tidak ada token di tokens.json (filter='{args.filter}')")
        sys.exit(1)

    print(f"[CONFIG] proxy mode: {proxy_mode}")
    results = check_offer_batch(args.filter, proxy=chosen_proxy)
    print_protocol_results(results)

    if not args.no_log:
        print(f"\n[LOG] Logging {len(results)} hasil ke output/offer_checks.*")
        for r in results:
            email = r.get("email", "?")
            log_offer_check(email, r, source="batch")

        stats = get_offer_stats()
        print(f"[LOG] Total di log: {stats['total']} akun, "
              f"Plus eligible: {stats.get('plus_eligible', 0)}, "
              f"Business eligible: {stats.get('business_eligible', 0)}")


if __name__ == "__main__":
    main()