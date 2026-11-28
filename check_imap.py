"""check_imap.py — Test Gmail IMAP + dump semua email."""
import argparse
import sys

from config import config
from imap_checker import (
    test_imap_connection,
    fetch_verification_code,
    dump_all_emails,
    print_emails_dump,
)


def main():
    parser = argparse.ArgumentParser(description="Test Gmail IMAP")
    parser.add_argument("--user", default=None, help="Override IMAP_USER")
    parser.add_argument("--folder", default=None)
    parser.add_argument("--timeout", type=int, default=None)
    parser.add_argument("--test-to", default=None,
                        help="Cari OTP untuk alamat ini")
    parser.add_argument("--dump", action="store_true",
                        help="Dump semua email dalam window (debug)")
    parser.add_argument("--dump-window", type=int, default=3600,
                        help="Window dump dalam detik (default 3600 = 1 jam)")
    parser.add_argument("--dump-limit", type=int, default=50,
                        help="Max email yang di-dump (default 50)")
    args = parser.parse_args()

    config. validate()

    user = args.user or config.IMAP_USER
    folder = args.folder or config.IMAP_FOLDER
    timeout = args.timeout or config.IMAP_TIMEOUT

    print("=" * 60)
    print("Gmail IMAP Test")
    print("=" * 60)
    print(f"Server : {config.IMAP_SERVER}:{config.IMAP_PORT}")
    print(f"User   : {user}")
    print(f"Folder : {folder}")
    print("-" * 60)

    # 1. Test koneksi
    result = test_imap_connection(
        imap_server=config.IMAP_SERVER,
        imap_port=config.IMAP_PORT,
        email_addr=user,
        password=config.IMAP_PASSWORD,
        folder=folder,
        timeout=timeout,
    )
    print("-" * 60)
    if not result.ok:
        print(f"✗ GAGAL — {result.error}")
        sys.exit(1)
    print(f"✓ OK — {result.inbox_count} email di '{folder}'")

    # 2. Dump semua email (kalau --dump)
    if args.dump:
        emails = dump_all_emails(
            imap_server=config.IMAP_SERVER,
            imap_port=config.IMAP_PORT,
            imap_user=config.IMAP_USER,
            imap_password=config.IMAP_PASSWORD,
            folder=folder,
            since_seconds=args.dump_window,
            max_emails=args.dump_limit,
        )
        print_emails_dump(emails, target=args.test_to)
        return

    # 3. Cari OTP untuk alamat tertentu
    if args.test_to:
        print("-" * 60)
        print(f"Mencari OTP untuk: {args.test_to}")
        code = fetch_verification_code(
            target_email=args.test_to,
            imap_server=config.IMAP_SERVER,
            imap_port=config.IMAP_PORT,
            imap_user=config.IMAP_USER,
            imap_password=config.IMAP_PASSWORD,
            folder=folder,
            since_seconds=config.OTP_LOOKBACK_SECONDS,
        )
        if code:
            print(f"\n✓ OTP: {code}")
        else:
            print(f"\n✗ Tidak ada OTP untuk {args.test_to}")
            sys.exit(2)


if __name__ == "__main__":
    main()