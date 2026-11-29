"""config.py — Load semua config dari .env"""
import os
from dotenv import load_dotenv

load_dotenv()


def _get_bool(key: str, default: bool = False) -> bool:
    return os.getenv(key, str(default)).lower() in ("1", "true", "yes", "y")


def _get_int(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, default))
    except (TypeError, ValueError):
        return default


def _get_list(key: str, default: str) -> list[str]:
    return [s.strip() for s in os.getenv(key, default).split(",") if s.strip()]


class Config:
    # EMAIL
    EMAIL_DOMAIN = os.getenv("EMAIL_DOMAIN", "dankastur.com")

    # IMAP (Gmail)
    IMAP_SERVER   = os.getenv("IMAP_SERVER", "imap.gmail.com")
    IMAP_PORT     = _get_int("IMAP_PORT", 993)
    IMAP_USER     = os.getenv("IMAP_USER", "")
    IMAP_PASSWORD = os.getenv("IMAP_PASSWORD", "")
    IMAP_FOLDER   = os.getenv("IMAP_FOLDER", "INBOX")
    IMAP_FOLDERS  = _get_list("IMAP_FOLDERS", "INBOX,[Gmail]/Spam,Junk,Bulk")
    IMAP_LABEL    = os.getenv("IMAP_LABEL", "")

    # ROUTER
    ROUTER_BASE     = os.getenv("ROUTER_BASE", "https://ai.dankastur.com")
    ROUTER_PASSWORD = os.getenv("ROUTER_PASSWORD", "aaa")

    # IMAP PRE-FLIGHT
    IMAP_CHECK     = _get_bool("IMAP_CHECK", True)
    IMAP_TIMEOUT   = _get_int("IMAP_TIMEOUT", 15)
    IMAP_FAIL_FAST = _get_bool("IMAP_FAIL_FAST", True)

    # IMAP LISTENER
    IMAP_POLL_INTERVAL = _get_int("IMAP_POLL_INTERVAL", 2)

    # URL
    SIGNUP_URL  = os.getenv("SIGNUP_URL", "https://chatgpt.com/auth/login")
    CHATGPT_URL = os.getenv("CHATGPT_URL", "https://chatgpt.com/")

    # TIMING
    ACCOUNT_COUNT      = _get_int("ACCOUNT_COUNT", 3)
    DELAY_BETWEEN      = _get_int("DELAY_BETWEEN", 30)
    DELAY_BEFORE_OFFER = _get_int("DELAY_BEFORE_OFFER", 8)
    DEFAULT_TIMEOUT    = _get_int("DEFAULT_TIMEOUT", 60000)

    # BROWSER
    BROWSER_CHANNEL = os.getenv("BROWSER_CHANNEL", "chrome")
    HEADLESS        = _get_bool("HEADLESS", False)

    # OTP (IMAP)
    OTP_TIMEOUT          = _get_int("OTP_TIMEOUT", 300)
    OTP_INTERVAL         = _get_int("OTP_INTERVAL", 5)
    OTP_LOOKBACK_SECONDS = _get_int("OTP_LOOKBACK_SECONDS", 600)

    # MULTI-THREAD
    MAX_THREADS  = _get_int("MAX_THREADS", 3)
    THREAD_DELAY = _get_int("THREAD_DELAY", 10)
    TASK_TIMEOUT = _get_int("TASK_TIMEOUT", 600)

    # PROXY
    PROXY_FILE             = os.getenv("PROXY_FILE", "proxies.txt")
    PROXY                  = os.getenv("PROXY", "")
    PROXY_RETRY            = _get_int("PROXY_RETRY", 3)
    PROXY_DISABLE          = _get_bool("PROXY_DISABLE", False)
    PROXY_MAX_LATENCY_MS   = _get_int("PROXY_MAX_LATENCY_MS", 500)
    PROXY_VALIDATE_TIMEOUT = _get_int("PROXY_VALIDATE_TIMEOUT", 8)

    # CREATE RETRY
    CREATE_MAX_ATTEMPTS = _get_int("CREATE_MAX_ATTEMPTS", 3)
    CREATE_RETRY_DELAY  = _get_int("CREATE_RETRY_DELAY", 15)

    # SMSBOWER
    SMSBOWER_API_KEY       = os.getenv("SMSBOWER_API_KEY", "")
    SMSBOWER_MAIL_SERVICE  = os.getenv("SMSBOWER_MAIL_SERVICE", "dr")
    SMSBOWER_MAIL_DOMAIN   = os.getenv("SMSBOWER_MAIL_DOMAIN", "outlook.com")
    SMSBOWER_MAX_PRICE     = _get_int("SMSBOWER_MAX_PRICE", 0)
    SMSBOWER_CODE_TIMEOUT  = _get_int("SMSBOWER_CODE_TIMEOUT", 300)
    SMSBOWER_CODE_INTERVAL = _get_int("SMSBOWER_CODE_INTERVAL", 5)
    SMSBOWER_KEEP_OPEN     = _get_bool("SMSBOWER_KEEP_OPEN", True)

    # OTP INSTAN
    OTPINSTAN_API_KEY       = os.getenv("OTPINSTAN_API_KEY", "")
    OTPINSTAN_SERVER        = os.getenv("OTPINSTAN_SERVER", "wa")
    OTPINSTAN_SERVICE_ID    = _get_int("OTPINSTAN_SERVICE_ID", 0)
    OTPINSTAN_MAX_PRICE     = _get_int("OTPINSTAN_MAX_PRICE", 0)
    OTPINSTAN_POLL_INTERVAL = _get_int("OTPINSTAN_POLL_INTERVAL", 5)
    OTPINSTAN_PHONE_TIMEOUT = _get_int("OTPINSTAN_PHONE_TIMEOUT", 300)
    OTPINSTAN_REUSE_COUNT   = _get_int("OTPINSTAN_REUSE_COUNT", 1)
    OTPINSTAN_CANCEL_AT_END = _get_bool("OTPINSTAN_CANCEL_AT_END", False)

    # FASTAPI
    API_KEY                 = os.getenv("API_KEY", "")
    API_HOST                = os.getenv("API_HOST", "0.0.0.0")
    API_PORT                = _get_int("API_PORT", 8000)
    API_MAX_CONCURRENT_JOBS = _get_int("API_MAX_CONCURRENT_JOBS", 1)

    @classmethod
    def smsbower_enabled(cls) -> bool:
        return bool(cls.SMSBOWER_API_KEY)

    @classmethod
    def otpinstan_enabled(cls) -> bool:
        return bool(cls.OTPINSTAN_API_KEY) and cls.OTPINSTAN_SERVICE_ID > 0

    @classmethod
    def proxy_enabled(cls) -> bool:
        return not cls.PROXY_DISABLE

    @classmethod
    def validate(cls):
        if not cls.smsbower_enabled():
            if not cls.IMAP_USER:
                raise ValueError("IMAP_USER belum di-set (dan SMSBOWER_API_KEY kosong)")
            if not cls.IMAP_PASSWORD:
                raise ValueError("IMAP_PASSWORD belum di-set (dan SMSBOWER_API_KEY kosong)")
        if not cls.EMAIL_DOMAIN and not cls.smsbower_enabled():
            raise ValueError("EMAIL_DOMAIN belum di-set (dan SMSBOWER_API_KEY kosong)")

    @classmethod
    def summary(cls) -> str:
        email_mode = (
            f"SMSBower temp mail (domain={cls.SMSBOWER_MAIL_DOMAIN}, "
            f"service={cls.SMSBOWER_MAIL_SERVICE})"
            if cls.smsbower_enabled()
            else f"@{cls.EMAIL_DOMAIN} + IMAP"
        )
        otp_mode = (
            f"OTP Instan (service_id={cls.OTPINSTAN_SERVICE_ID}, "
            f"server={cls.OTPINSTAN_SERVER}, "
            f"reuse={cls.OTPINSTAN_REUSE_COUNT}, "
            f"cancel_at_end={cls.OTPINSTAN_CANCEL_AT_END})"
            if cls.otpinstan_enabled()
            else "Dummy phone number"
        )
        proxy_mode = (
            f"file={cls.PROXY_FILE} (random per akun, max_latency={cls.PROXY_MAX_LATENCY_MS}ms)"
            if cls.proxy_enabled()
            else "(disabled)"
        )
        return (
            f"Email source : {email_mode}\n"
            f"Forward ke   : {cls.IMAP_USER or '(none)'}\n"
            f"IMAP         : {cls.IMAP_SERVER}:{cls.IMAP_PORT} (folders={cls.IMAP_FOLDERS})\n"
            f"Jumlah akun  : {cls.ACCOUNT_COUNT}\n"
            f"Max threads  : {cls.MAX_THREADS}\n"
            f"Thread delay : {cls.THREAD_DELAY}s\n"
            f"Task timeout : {cls.TASK_TIMEOUT}s\n"
            f"Create retry : {cls.CREATE_MAX_ATTEMPTS} attempts (delay {cls.CREATE_RETRY_DELAY}s)\n"
            f"IMAP poll    : {cls.IMAP_POLL_INTERVAL}s\n"
            f"OTP timeout  : {cls.OTP_TIMEOUT}s (interval {cls.OTP_INTERVAL}s)\n"
            f"SMSBower OTP : {cls.SMSBOWER_CODE_TIMEOUT}s (interval {cls.SMSBOWER_CODE_INTERVAL}s)\n"
            f"Phone verify : {otp_mode}\n"
            f"Browser      : {cls.BROWSER_CHANNEL} (headless={cls.HEADLESS})\n"
            f"Proxy        : {proxy_mode}\n"
            f"API          : {cls.API_HOST}:{cls.API_PORT} "
            f"(api_key={'SET' if cls.API_KEY else 'DISABLED'}, "
            f"max_jobs={cls.API_MAX_CONCURRENT_JOBS})\n"
            f"Signup URL   : {cls.SIGNUP_URL}"
        )


config = Config()