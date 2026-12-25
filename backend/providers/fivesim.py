"""5SIM adapter. Enable with PROVIDER_FIVESIM_TYPE=backend.providers.fivesim:FiveSim"""
import logging
import requests
from .base import BaseProvider

log = logging.getLogger(__name__)
PRODUCTS = {"gmail": "google", "youtube": "google"}  # 5SIM product names


class FiveSim(BaseProvider):
    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps = apps
        self.base_url = self.base_url or "https://5sim.net/v1"

    def _get(self, path, auth=True, **params):
        headers = {"Accept": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {self.api_key}"
        res = requests.get(self.base_url + path, headers=headers, params=params, timeout=8)
        res.raise_for_status()
        return res.json()  # plain-text errors such as "no free phones" raise here

    def quote(self, country):
        slug = country["slug"]
        products = self._get("/guest/prices", auth=False, country=slug).get(slug, {})
        out = {}
        for app in self.apps:
            live = [o for o in products.get(PRODUCTS.get(app, app), {}).values()
                    if o.get("count", 0) > 0 and o.get("cost", 0) > 0]
            if live:
                best = min(live, key=lambda o: o["cost"])
                out[app] = {"cost": float(best["cost"]), "rate": best.get("rate")}
        return out

    def buy(self, country, app, max_cost):
        if not max_cost or max_cost <= 0:
            raise RuntimeError("Uncapped purchase refused")
        # 5SIM applies maxPrice only with the "any" operator
        order = self._get(f"/user/buy/activation/{country['slug']}/any/{PRODUCTS.get(app, app)}",
                          maxPrice=max_cost)
        ref = str(order["id"])
        if float(order["price"]) > max_cost + 1e-9:
            log.error("FIVESIM_OVER_CAP order=%s price=%s cap=%s", ref, order["price"], max_cost)
            self.cancel(ref)
            raise RuntimeError("Price above cap")
        return {"ref": ref, "phone": str(order["phone"])}

    def check(self, ref, age_seconds):
        order = self._get(f"/user/check/{ref}")
        sms = order.get("sms") or []
        if sms:
            return "RECEIVED", str(sms[-1].get("code") or sms[-1].get("text", ""))
        dead = order.get("status") in ("CANCELED", "TIMEOUT", "BANNED")
        return ("EXPIRED" if dead else "PENDING"), None

    def cancel(self, ref):
        if self._get(f"/user/cancel/{ref}").get("status") != "CANCELED":
            raise RuntimeError("Cancel refused")

    def health(self):
        return float(self._get("/user/profile")["balance"]) > 0
