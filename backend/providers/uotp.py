"""UOTP adapter (INR). PROVIDER_UOTP_TYPE=backend.providers.uotp:Uotp
UOTP's terms (uotp.in/terms) prohibit reselling: get written permission before enabling.
Only the buy reply is documented; other replies are parsed defensively and unknown shapes are logged."""
import logging
import math
import re
import threading
import time
import requests
from .base import BaseProvider

log = logging.getLogger(__name__)
API = "https://api.uotp.store/v1"
NAMES = {"whatsapp": ("whatsapp",), "telegram": ("telegram",), "discord": ("discord",),
         "google": ("google",), "gmail": ("gmail", "google"), "youtube": ("youtube", "google")}
CODE = re.compile(r"(?<!\d)(\d{3}-\d{3}|\d{4,8})(?!\d)")


def _norm(text):
    return re.sub("[^a-z0-9]", "", str(text).lower())


def _rows(data, key):
    if isinstance(data, dict):
        data = data.get(key) or data.get("data") or []
    return [r if isinstance(r, dict) else {"name": r} for r in data]


def _match(rows, wanted):
    """(row, identifier to send back) for the first wanted name, else (None, None)."""
    for name in wanted:
        for row in rows:
            ids = [row.get(k) for k in ("code", "slug", "service", "id", "name")]
            if _norm(name) in {_norm(v) for v in ids if v is not None}:
                return row, next(v for v in ids if v is not None)
    return None, None


class Uotp(BaseProvider):
    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps = apps
        self.enabled = str(cfg.get("enabled", "false")).lower() in ("true", "1", "yes")  # opt-in
        self.markup = float(cfg.get("markup") or 1.0)
        self.base_url = self.base_url or API
        self.lock, self.lists, self.checked = threading.Lock(), {}, {}

    def validate(self):
        if not self.api_key or self.markup <= 0 or not self.base_url.startswith("https://"):
            raise RuntimeError(f"Provider {self.id} needs api_key, a positive markup and an https base_url")

    def price_inr(self, cost):
        return math.ceil(round(cost * self.markup, 6))  # already INR: no exchange rate

    def _call(self, method, path, **kwargs):
        res = requests.request(method, self.base_url + path, timeout=7, **kwargs,
                               headers={"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"})
        try:
            data = res.json()
        except ValueError:
            data = None
        refused = isinstance(data, dict) and data.get("success") is False
        if not 200 <= res.status_code < 300 or data is None or refused:
            log.warning("UOTP_ERROR path=%s status=%s body=%r", path, res.status_code, res.text[:200])
            raise RuntimeError(f"UOTP {path} failed: HTTP {res.status_code}")
        return data

    def _list(self, name):
        """Services and countries change slowly and the daily request limit is tight: keep 10 minutes."""
        with self.lock:
            hit = self.lists.get(name)
            if not hit or hit[0] < time.time():
                rows = _rows(self._call("GET", f"/{name}"), name)
                hit = self.lists[name] = (time.time() + 600, rows)
            return hit[1]

    def _offers(self, country):
        """{app: (service_id, country_id, price in INR)}"""
        row, cid = _match(self._list("countries"), (country["slug"], country["name"]))
        if row is None:
            return {}
        services = self._list("services")
        local = {_norm(cid), _norm(country["slug"]), _norm(country["name"])}
        services = [s for s in services if not s.get("country") or _norm(s["country"]) in local]
        out = {}
        for app in self.apps:
            service, sid = _match(services, NAMES.get(app, (app,)))
            try:
                price = float(service.get("price", service.get("cost")))
                stock = service.get("stock", service.get("count"))
                if price > 0 and (stock is None or float(stock) > 0):
                    out[app] = (sid, cid, price)
            except (AttributeError, TypeError, ValueError):
                continue
        if not out and services:
            log.warning("UOTP_NO_MATCH country=%s sample=%r", cid, services[0])
        return out

    def quote(self, country):
        return {a: {"cost": o[2], "rate": None} for a, o in self._offers(country).items()}

    def buy(self, country, app, max_cost):
        offer = self._offers(country).get(app)
        if not offer or not max_cost or offer[2] > max_cost:
            raise RuntimeError("Sold out or above the price cap")
        data = self._call("POST", "/number/buy", json={"service": offer[0], "country": offer[1]})
        ref = str(data["id"])
        # The API has no max price, so check what was actually charged
        if float(data.get("price") or 0) > max_cost + 1e-9:
            log.error("UOTP_OVER_CAP ref=%s price=%s cap=%s", ref, data["price"], max_cost)
            self.cancel(ref)
            raise RuntimeError("Price above cap")
        return {"ref": ref, "phone": str(data["number"])}

    def check(self, ref, age_seconds):
        hit = self.checked.get(ref)
        if hit and hit[0] > time.time():
            return hit[1]  # at most one upstream poll per order every 10s
        data = self._call("GET", f"/number/{ref}/sms")
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        sms = body.get("sms") or body.get("messages")
        if isinstance(sms, list):
            sms = sms[-1] if sms else None
        if isinstance(sms, dict):
            sms = sms.get("otp") or sms.get("code") or sms.get("message") or sms.get("text")
        found = CODE.search(str(body.get("otp") or body.get("code") or sms or ""))
        state = str(body.get("status", "")).lower()
        if found:
            result = "RECEIVED", found[1]
        elif state in ("cancelled", "canceled", "expired", "refunded"):
            result = "EXPIRED", None
        else:
            result = "PENDING", None
            if not state:
                log.warning("UOTP_CHECK_SHAPE ref=%s keys=%s", ref, sorted(body))
        self.checked[ref] = (time.time() + 10, result)
        return result

    def cancel(self, ref):
        self._call("POST", f"/number/{ref}/cancel")  # raises on non-200 or success=false
        self.checked.pop(ref, None)

    def health(self):
        data = self._call("GET", "/balance")
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        return float(body.get("balance", 0)) > 0
