"""
smsbower_provider.py — SMSBower temp mail client.

Docs: https://smsbower.app/api (Temporary mail tab).
Dipakai di create & oauth mode untuk email temp + OTP via API.

Flow: getActivation → signup/oauth → getCode → setStatus(5 keep open / 3 close / 2 cancel)
"""
import time

import requests


class SMSBowerMailClient:
    BASE = "https://smsbower.page/api/mail"

    def __init__(self, api_key: str):
        self.api_key = api_key

    # ---------- activation ----------
    def get_activation(self, service: str, domain: str,
                       max_price: int = None, ref: str = None,
                       alias: int = 0) -> dict:
        """
        Request temp mail. Response sukses:
          {"status": 1, "mail": "...", "mailId": 4}
        """
        params = {
            "api_key": self.api_key,
            "service": service,
            "domain": domain,
        }
        if max_price:
            params["maxPrice"] = int(max_price)
        if ref:
            params["ref"] = ref
        if alias:
            params["alias"] = int(alias)
        try:
            r = requests.get(
                f"{self.BASE}/getActivation",
                params=params, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"status": 0, "error": str(e)}

    # ---------- code ----------
    def get_code(self, mail_id) -> dict:
        """Poll code. Response sukses: {"status": 1, "code": "123456"}"""
        try:
            r = requests.get(
                f"{self.BASE}/getCode",
                params={"api_key": self.api_key, "mailId": mail_id},
                timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"status": 0, "error": str(e)}

    # ---------- status ----------
    def set_status(self, mail_id, status: int) -> dict:
        """
        status: 2 = cancel (refund)
                3 = finish (close & charge)
                5 = wait for next code (keep open)
        """
        try:
            r = requests.get(
                f"{self.BASE}/setStatus",
                params={
                    "api_key": self.api_key,
                    "id": mail_id,
                    "status": int(status),
                }, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"status": 0, "error": str(e)}

    # ---------- info ----------
    def get_prices(self, service: str, domain: str = None) -> dict:
        params = {"api_key": self.api_key, "service": service}
        if domain:
            params["domain"] = domain
        try:
            r = requests.get(
                f"{self.BASE}/getPriceRests", params=params, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"status": 0, "error": str(e)}

    def list_services(self) -> dict:
        try:
            r = requests.get(
                "https://smsbower.page/stubs/handler_api.php",
                params={
                    "api_key": self.api_key,
                    "action": "getMailServicesList",
                }, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"status": "error", "error": str(e)}

    # ---------- wait helper ----------
    def wait_for_code(self, mail_id, timeout: int = 300,
                      interval: int = 5) -> str | None:
        """
        Poll getCode sampai code diterima atau activation closed.

        Return code string, atau None kalau timeout / canceled.
        """
        start = time.time()
        last_error = None
        while time.time() - start < timeout:
            resp = self.get_code(mail_id)
            if resp.get("status") == 1 and resp.get("code"):
                code = str(resp["code"]).strip()
                print(f"[SMSBOWER] ✓ Code diterima: {code}")
                return code
            err = (resp.get("error") or "").strip()
            if err and err != last_error:
                print(f"[SMSBOWER] {err}")
                last_error = err
                if "cancel" in err.lower():
                    print(f"[SMSBOWER] Activation canceled, stop polling")
                    return None
            time.sleep(interval)
        print(f"[SMSBOWER] Timeout {timeout}s (mailId={mail_id})")
        return None