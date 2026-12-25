"""TextVerified API v2 adapter (US only). PROVIDER_TEXTVERIFIED_TYPE=backend.providers.textverified:TextVerified"""
import logging
import os
import re
import threading
import time
from datetime import datetime
import requests
from .base import BaseProvider

log = logging.getLogger(__name__)
ROOT = "https://www.textverified.com"
V2 = "/api/pub/v2"
SERVICES = {"whatsapp": "whatsapp", "telegram": "telegram", "discord": "discord",
            "google": "google", "gmail": "google", "youtube": "google"}
DEAD = {"verificationCanceled", "verificationTimedOut", "verificationReported", "verificationRefunded"}


class TextVerified(BaseProvider):
    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps = apps
        self.email = os.getenv(f"PROVIDER_{pid.upper()}_EMAIL") or cfg.get("email", "")
        self.token, self.expires, self.lock = None, 0, threading.Lock()

    def validate(self):
        super().validate()
        if not self.email:
            raise RuntimeError(f"Provider {self.id} needs PROVIDER_{self.id.upper()}_EMAIL")

    def _bearer(self):
        with self.lock:
            if not self.token or time.time() > self.expires - 60:
                res = requests.post(ROOT + V2 + "/auth", timeout=7,
                                    headers={"X-API-KEY": self.api_key, "X-API-USERNAME": self.email})
                if res.status_code != 200:
                    raise RuntimeError(f"TextVerified auth: HTTP {res.status_code} {res.text[:120]}")
                data = res.json()
                # trim .NET's 7-digit fractions so any Python version can parse the date
                stamp = re.sub(r"(\.\d{6})\d+", r"\1", data["expiresAt"]).replace("Z", "+00:00")
                self.token, self.expires = data["token"], datetime.fromisoformat(stamp).timestamp()
            return self.token

    def _call(self, method, path, **kwargs):
        for attempt in (1, 2):
            res = requests.request(method, ROOT + path, timeout=7,
                                   headers={"Authorization": f"Bearer {self._bearer()}"}, **kwargs)
            if res.status_code != 401 or attempt == 2:
                break
            self.token = None  # expired early: fetch a new one and retry once
        if not 200 <= res.status_code < 300:
            raise RuntimeError(f"TextVerified {path}: HTTP {res.status_code} {res.text[:120]}")
        return res.json() if res.text else {}

    def quote(self, country):
        if country["slug"] != "usa":
            return {}
        found = {}
        for name in sorted({SERVICES[a] for a in self.apps if a in SERVICES}):
            try:
                data = self._call("POST", V2 + "/pricing/verifications", json={
                    "serviceName": name, "areaCode": False, "carrier": False,
                    "numberType": "mobile", "capability": "sms"})  # mobile = non-VoIP
                if float(data["price"]) > 0:
                    found[name] = {"cost": float(data["price"]), "rate": None}
            except Exception as e:
                log.warning("TEXTVERIFIED_QUOTE service=%s error=%.200s", name, e)
        return {a: found[SERVICES[a]] for a in self.apps if SERVICES.get(a) in found}

    def buy(self, country, app, max_cost):
        if country["slug"] != "usa" or not max_cost or max_cost <= 0:
            raise RuntimeError("Purchase refused")
        link = self._call("POST", V2 + "/verifications", json={
            "serviceName": SERVICES[app], "capability": "sms", "maxPrice": max_cost})
        path = link["href"].replace(ROOT, "")
        ref = path.rstrip("/").split("/")[-1]
        try:
            order = self._call("GET", path)
            if float(order["totalCost"]) > max_cost + 1e-9:
                raise RuntimeError("Price above cap")
            digits = re.sub(r"\D", "", order["number"])
            return {"ref": ref, "phone": "+1" + digits[-10:]}
        except Exception:
            log.error("TEXTVERIFIED_BUY_FAILED_AFTER_CREATE ref=%s", ref)
            self.cancel(ref)
            raise

    def check(self, ref, age_seconds):
        messages = self._call("GET", V2 + "/sms",
                              params={"reservationId": ref, "reservationType": "verification"}).get("data") or []
        if messages:
            latest = max(messages, key=lambda m: m.get("createdAt", ""))
            return "RECEIVED", latest.get("parsedCode") or latest.get("smsContent")
        state = self._call("GET", f"{V2}/verifications/{ref}").get("state")
        return ("EXPIRED" if state in DEAD else "PENDING"), None

    def cancel(self, ref):
        self._call("POST", f"{V2}/verifications/{ref}/cancel")

    def health(self):
        return float(self._call("GET", V2 + "/account/me")["currentBalance"]) > 0
