"""
otp_provider.py — OTP Instan API client untuk nomor virtual.

Docs: https://otpinstan.com (Server WA = server 6).
Dipakai di OAuth flow untuk ambil nomor + polling OTP via WhatsApp.

Fitur:
  - wait_for_otp: nunggu OTP apa saja
  - wait_for_new_otp: nunggu OTP yang BEDA dari sebelumnya (untuk reuse nomor)
"""
import time

import requests


OTPINSTAN_BASE = "https://otpinstan.com/api/reseller"


class OTPInstanClient:
    """
    Client OTP Instan. Method utama:

      client = OTPInstanClient("otpk_xxx", server="wa")
      order  = client.order(service_id=37)        # {order_id, phone, ...}
      otp    = client.wait_for_otp(order_id, timeout=300)
      otp    = client.wait_for_new_otp(order_id, last_otp="123456", timeout=300)
      client.cancel(order_id)
    """

    def __init__(self, api_key: str, server: str = "wa"):
        self.api_key = api_key
        self.server = server
        self.base = f"{OTPINSTAN_BASE}/{server}"
        self.headers = {
            "X-Api-Key": api_key,
            "Accept": "application/json",
        }

    # ---------- queries ----------
    def get_services(self) -> dict:
        try:
            r = requests.get(
                f"{self.base}/services.php",
                headers=self.headers, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"success": False, "message": str(e)}

    def get_balance(self) -> dict:
        try:
            r = requests.get(
                f"{OTPINSTAN_BASE}/balance.php",
                headers=self.headers, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"success": False, "message": str(e)}

    # ---------- order ----------
    def order(self, service_id: int, tier_price: int = None,
              max_price: int = None, operator: str = None) -> dict:
        data = {"service_id": service_id}
        if tier_price:
            data["tier_price"] = tier_price
        if max_price:
            data["max_price"] = max_price
        if operator:
            data["operator"] = operator
        try:
            r = requests.post(
                f"{self.base}/order.php",
                headers=self.headers, data=data, timeout=30,
            )
            return r.json()
        except Exception as e:
            return {"success": False, "message": str(e)}

    # ---------- check / poll ----------
    def check(self, order_id: str) -> dict:
        try:
            r = requests.get(
                f"{self.base}/check.php",
                headers=self.headers,
                params={"order_id": order_id}, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"success": False, "message": str(e)}

    def wait_for_otp(self, order_id: str, timeout: int = 300,
                     interval: int = 5) -> dict | None:
        """
        Polling sampai OTP masuk atau timeout.

        Return:
          {"otp": "123456", "sms_text": "..."} kalau dapat,
          None kalau timeout / cancelled.
        """
        start = time.time()
        last_status = None
        while time.time() - start < timeout:
            resp = self.check(order_id)
            if not resp.get("success"):
                print(f"[OTPINSTAN] check fail: {resp.get('message')}")
            else:
                status = resp.get("status")
                otp = resp.get("otp_code") or resp.get("otp")
                sms = resp.get("sms_text")
                if status != last_status:
                    print(f"[OTPINSTAN] order={order_id} status={status}")
                    last_status = status
                if otp:
                    print(f"[OTPINSTAN] ✓ OTP: {otp}")
                    return {"otp": otp, "sms_text": sms}
                if status in ("cancelled", "finished"):
                    print(f"[OTPINSTAN] order {order_id} berakhir: {status}")
                    return None
            time.sleep(interval)
        print(f"[OTPINSTAN] timeout {timeout}s untuk {order_id}")
        return None

    def wait_for_new_otp(self, order_id: str, last_otp: str | None = None,
                         timeout: int = 300, interval: int = 5) -> dict | None:
        """
        Wait for OTP yang BEDA dari last_otp.

        Untuk reuse nomor antar akun:
          - Account 1 dapat '123456' → simpan ke shared_ctx['last_otp']
          - Account 2 pass last_otp='123456', method ini nunggu sampai
            OTP yang beda muncul (bukan return OTP lama lagi).

        Kalau last_otp=None → perilaku sama dengan wait_for_otp.
        """
        start = time.time()
        last_status = None
        while time.time() - start < timeout:
            resp = self.check(order_id)
            if not resp.get("success"):
                print(f"[OTPINSTAN] check fail: {resp.get('message')}")
                time.sleep(interval)
                continue
            status = resp.get("status")
            otp = resp.get("otp_code") or resp.get("otp")
            sms = resp.get("sms_text")
            if status != last_status:
                print(f"[OTPINSTAN] order={order_id} status={status}")
                last_status = status
            if otp and otp != last_otp:
                print(f"[OTPINSTAN] ✓ OTP baru: {otp} (last was {last_otp})")
                return {"otp": otp, "sms_text": sms}
            if otp and otp == last_otp:
                pass  # OTP lama masih muncul → tunggu
            if status in ("cancelled", "finished"):
                print(f"[OTPINSTAN] order {order_id} berakhir: {status}")
                return None
            time.sleep(interval)
        print(f"[OTPINSTAN] timeout {timeout}s tunggu OTP baru (order={order_id})")
        return None

    # ---------- cancel ----------
    def cancel(self, order_id: str) -> dict:
        try:
            r = requests.post(
                f"{self.base}/cancel.php",
                headers=self.headers,
                data={"order_id": order_id}, timeout=20,
            )
            return r.json()
        except Exception as e:
            return {"success": False, "message": str(e)}