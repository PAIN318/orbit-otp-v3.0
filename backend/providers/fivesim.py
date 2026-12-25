"""5SIM adapter. Enable with PROVIDER_FIVESIM_TYPE=backend.providers.fivesim:FiveSim"""
import logging
from concurrent.futures import ThreadPoolExecutor
import requests
from .base import BaseProvider

log = logging.getLogger(__name__)
API = "https://5sim.net/v1"
# Orbit app -> 5SIM product name
PRODUCTS = {"telegram": "telegram", "whatsapp": "whatsapp", "discord": "discord",
            "gmail": "google", "youtube": "google"}


def _slug(value):
    return str(value).strip().lower()


def _product(app):
    return PRODUCTS.get(_slug(app), _slug(app))


class FiveSim(BaseProvider):
    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps = apps
        if self.base_url and self.base_url != API:
            log.warning("FIVESIM_BASE_URL_IGNORED configured=%r using=%s", self.base_url, API)
        self.base_url = API  # fixed: a wrong path 404s, and a wrong host would receive the API key

    def _get(self, path, auth=True, **params):
        headers = {"Accept": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {self.api_key}"
        res = requests.get(self.base_url + path, headers=headers, params=params, timeout=8)
        res.raise_for_status()
        return res.json()  # plain-text errors such as "no free phones" raise here

    def _operators(self, country, product):
        """{operator: {cost, count, rate}}, or None if the request failed. Always logs why it is empty."""
        try:
            res = requests.get(self.base_url + "/guest/prices", headers={"Accept": "application/json"},
                               params={"country": country, "product": product}, timeout=6)
            if res.status_code != 200:
                log.warning("FIVESIM_QUOTE_HTTP url=%s status=%s body=%r",
                            res.url, res.status_code, res.text[:100])
                return None
            data = res.json()
        except (requests.RequestException, ValueError) as e:
            log.warning("FIVESIM_QUOTE_ERROR country=%s product=%s error=%s detail=%.200s",
                        country, product, type(e).__name__, e)
            return None
        # accept either nesting order: country -> product or product -> country
        for first, second in ((country, product), (product, country)):
            found = data.get(first) if isinstance(data, dict) else None
            found = found.get(second) if isinstance(found, dict) else None
            if found:
                return found
        log.warning("FIVESIM_QUOTE_EMPTY country=%s product=%s body=%r", country, product, res.text[:200])
        return {}

    def quote(self, country):
        slug = _slug(country["slug"])
        products = sorted({_product(app) for app in self.apps})
        with ThreadPoolExecutor(len(products)) as pool:
            found = dict(zip(products, pool.map(lambda p: self._operators(slug, p), products)))
        if all(v is None for v in found.values()):
            raise RuntimeError("5SIM unreachable")  # base class then retries after 10s
        out = {}
        for app in self.apps:
            operators = found[_product(app)] or {}
            live = [o for o in operators.values()
                    if isinstance(o, dict) and o.get("count", 0) > 0 and o.get("cost", 0) > 0]
            if live:
                best = min(live, key=lambda o: o["cost"])
                out[app] = {"cost": float(best["cost"]), "rate": best.get("rate")}
            elif operators:
                log.warning("FIVESIM_NO_STOCK country=%s product=%s", slug, _product(app))
        return out

    def buy(self, country, app, max_cost):
        if not max_cost or max_cost <= 0:
            raise RuntimeError("Uncapped purchase refused")
        # 5SIM applies maxPrice only with the "any" operator
        order = self._get(f"/user/buy/activation/{_slug(country['slug'])}/any/{_product(app)}",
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
        try:
            balance = float(self._get("/user/profile")["balance"])
        except Exception as e:
            log.warning("FIVESIM_HEALTH error=%s detail=%.200s", type(e).__name__, e)
            return False
        if balance <= 0:
            log.warning("FIVESIM_HEALTH balance=0: quotes work, purchases will fail")
        return balance > 0
