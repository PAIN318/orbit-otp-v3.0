import logging
import os
import re
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import requests
from .base import BaseProvider

log = logging.getLogger(__name__)
MAP_TTL = int(os.getenv("SMSPOOL_MAP_TTL", "3600"))
# Service names tried in order. SMSPOOL_SERVICE_<APP>=<ID> overrides them.
ALIASES = {"telegram": ("telegram",), "gmail": ("gmail", "google"), "youtube": ("youtube", "gmail", "google"),
           "whatsapp": ("whatsapp",), "discord": ("discord",)}
SYNONYMS = (
    {"usa", "unitedstates", "unitedstatesofamerica"}, {"england", "unitedkingdom", "uk"},
    {"drcongo", "democraticrepublicofthecongo", "democraticrepublicofcongo", "congodemocraticrepublic"},
    {"bih", "bosniaandherzegovina"}, {"capeverde", "caboverde"}, {"northmacedonia", "macedonia"},
    {"macau", "macao"}, {"stlucia", "saintlucia"}, {"czechia", "czechrepublic"}, {"ivorycoast", "cotedivoire"},
    {"stvincentandgrenadines", "saintvincentandthegrenadines"}, {"stkittsandnevis", "saintkittsandnevis"},
    {"turkey", "turkiye"}, {"eswatini", "swaziland"}, {"myanmar", "burma"}, {"timorleste", "easttimor"},
    {"laos", "laopeoplesdemocraticrepublic"}, {"russia", "russianfederation"}, {"vietnam", "vietnam"},
)
DEAD = {2, 5, 6}  # /sms/check: expired, cancelled, refunded
def _norm(s):
    s = unicodedata.normalize("NFKD", str(s).replace("&", "and")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


class SMSPool(BaseProvider):
    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.base_url = self.base_url or "https://api.smspool.net"
        self.apps = apps
        self.dials = Counter(_digits(c["dial_code"]) for c in catalog)
        self.maps, self.unmapped = {}, set()

    def _call(self, method, path, **data):
        res = requests.request(method, self.base_url + path, data=data or None, timeout=10,
                               headers={"Authorization": f"Bearer {self.api_key}"})
        res.raise_for_status()
        return res.json()


    def _list(self, path):
        """Service or country list, cached for MAP_TTL. A failed refresh keeps the old rows."""
        expires, rows = self.maps.get(path, (0, []))
        if expires > time.time():
            return rows
        try:
            fresh = self._call("GET", path)
            if not isinstance(fresh, list) or not fresh:
                raise ValueError("empty list")
            rows, expires = fresh, time.time() + MAP_TTL
        except (requests.RequestException, ValueError) as e:
            log.warning("SMSPOOL_LIST_FAILED path=%s error=%s", path, type(e).__name__)
            expires = time.time() + 30
        self.maps[path] = (expires, rows)
        return rows


    def _service_id(self, app):
        override = os.getenv(f"SMSPOOL_SERVICE_{app.upper()}") if self.id == "smspool" else None
        override = self.cfg.get("services", {}).get(app) or override
        if override:
            return override
        rows = self._list("/service/retrieve_all")
        for alias in ALIASES[app]:
            # whole name first, then one part of a combined name such as "Google/Gmail"
            for split in (lambda n: [n], lambda n: re.split(r"[/,|()]", n)):
                hits = [r for r in rows if alias in map(_norm, split(str(r.get("name", ""))))]
                if hits:
                    self.unmapped.discard(app)
                    return str(min(hits, key=lambda r: len(str(r["name"])))["ID"])
        if rows and app not in self.unmapped:  # once per process, not on every quote
            self.unmapped.add(app)
            log.warning("SMSPOOL_SERVICE_UNMAPPED app=%s set SMSPOOL_SERVICE_%s=<ID>", app, app.upper())
        return None


    def _country_id(self, country):
        rows = self._list("/country/retrieve_all")
        names = {_norm(country["name"]), _norm(country["slug"])}
        for group in SYNONYMS:
            if names & group:
                names |= group
        hit = next((r for r in rows if _norm(r.get("name", "")) in names), None)
        if not hit:  # dial code, only when it points to exactly one country on both sides
            code = _digits(country["dial_code"])
            same = [r for r in rows if _digits(r.get("cc")) == code]
            if len(same) == 1 and self.dials[code] == 1:
                hit = same[0]
        return str(hit["ID"]) if hit else None

    def _price(self, cid, sid):
        try:
            data = self._call("POST", "/request/price", country=cid, service=sid)
            cost = float(data["price"])
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return None
        try:
            rate = float(data.get("success_rate"))
        except (TypeError, ValueError):
            rate = None
        return {"cost": cost, "rate": rate} if cost > 0 else None

    def quote(self, country):
        cid = self._country_id(country)
        ids = {app: cid and self._service_id(app) for app in self.apps}
        with ThreadPoolExecutor(len(ids)) as pool:
            found = zip(ids, pool.map(lambda sid: self._price(cid, sid) if sid else None, ids.values()))
        return {app: offer for app, offer in found if offer}

    def buy(self, country, app, max_cost):
        cid, sid = self._country_id(country), self._service_id(app)
        if not (cid and sid and max_cost):
            raise RuntimeError("Unmapped or uncapped purchase refused")
        data = self._call("POST", "/purchase/sms", country=cid, service=sid, max_price=max_cost, pricing_option=0)
        if not data.get("success"):
            log.warning("SMSPOOL_PURCHASE_FAILED country=%s app=%s message=%s",
                        country["slug"], app, data.get("message"))
            raise RuntimeError("Purchase refused")
        number = data.get("number") or f"{data.get('cc', '')}{data['phonenumber']}"
        return {"ref": str(data.get("order_id") or data["orderid"]), "phone": "+" + str(number).lstrip("+")}

    def check(self, ref, age_seconds):
        data = self._call("POST", "/sms/check", orderid=ref)
        if data.get("sms") not in (None, "", "0", 0):
            return "RECEIVED", str(data["sms"])
        return ("EXPIRED" if int(data.get("status") or 0) in DEAD else "PENDING"), None

    def cancel(self, ref):
        if not self._call("POST", "/sms/cancel", orderid=ref).get("success"):
            raise RuntimeError("Cancel refused")

    def health(self):
        return bool(self._list("/country/retrieve_all"))
