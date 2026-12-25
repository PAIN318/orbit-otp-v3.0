"""JuicySMS API v2 adapter. PROVIDER_JUICYSMS_TYPE=backend.providers.juicysms:JuicySms"""
import logging
import os
import requests
from .base import BaseProvider

log = logging.getLogger(__name__)
API = "https://juicysms.com/api/v2"
COUNTRIES = {"usa": "USA", "england": "UK", "netherlands": "NL", "philippines": "PH"}
SERVICES = {"whatsapp": ("whatsapp",), "telegram": ("telegram",), "discord": ("discord",),
            "google": ("google",), "gmail": ("gmail", "google"), "youtube": ("youtube", "google")}


class JuicySms(BaseProvider):
    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps = apps
        eur = os.getenv(f"PROVIDER_{pid.upper()}_EUR_TO_INR") or cfg.get("eur_to_inr")
        if eur:
            self.fx = float(eur)  # base price_inr() multiplies by this
        elif self.fx:
            log.warning("JUICYSMS_NO_EUR_RATE using usd_to_inr for EUR prices: you may undercharge")

    def validate(self):
        if not self.api_key or self.fx <= 0 or self.markup <= 0:
            raise RuntimeError(f"Provider {self.id} needs api_key, eur_to_inr and markup")

    def _call(self, method, path, **kwargs):
        res = requests.request(method, API + path, timeout=7, **kwargs,
                               headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"})
        if not 200 <= res.status_code < 300:
            try:
                reason = res.json().get("code")
            except (ValueError, AttributeError):
                reason = None
            raise RuntimeError(f"JuicySMS {path}: HTTP {res.status_code} {reason}")
        return res.json()

    def _services(self, code):
        """{app: (service_id, price in EUR)}"""
        rows = self._call("GET", "/services", params={"country": code})["data"]
        by_slug = {r["slug"]: r for r in rows}
        out = {}
        for app in self.apps:
            row = next((by_slug[s] for s in SERVICES.get(app, ()) if s in by_slug), None)
            price = row and row.get("price")
            if price and price.get("currency") == "EUR" and float(price["amount"]) > 0:
                out[app] = (row["id"], float(price["amount"]))
        return out

    def quote(self, country):
        code = COUNTRIES.get(country["slug"])
        if not code:
            return {}
        try:
            found = self._services(code)
        except Exception as e:
            log.warning("JUICYSMS_QUOTE country=%s error=%.200s", code, e)
            raise
        return {app: {"cost": price, "rate": None} for app, (_, price) in found.items()}

    def buy(self, country, app, max_cost):
        code = COUNTRIES.get(country["slug"])
        if not code or not max_cost or max_cost <= 0:
            raise RuntimeError("Purchase refused")
        service_id, _ = self._services(code)[app]
        order = self._call("POST", "/orders", json={
            "service_id": service_id, "country": code, "max_price": f"{max_cost:.2f}"})
        ref = str(order["id"])
        price = order.get("price")
        if price and float(price["amount"]) > max_cost + 1e-9:
            self.cancel(ref)
            raise RuntimeError("Price above cap")
        return {"ref": ref, "phone": order["phone_number"]}

    def check(self, ref, age_seconds):
        reply = self._call("GET", f"/orders/{ref}/messages")
        if reply["data"]:
            latest = reply["data"][-1]  # oldest first
            return "RECEIVED", latest.get("code") or latest.get("text")
        return ("PENDING" if reply["order_status"] == "pending" else "EXPIRED"), None

    def cancel(self, ref):
        if self._call("POST", f"/orders/{ref}/cancel").get("status") != "canceled":
            raise RuntimeError("Cancel refused")

    def health(self):
        return float(self._call("GET", "/account")["balance"]["amount"]) > 0
