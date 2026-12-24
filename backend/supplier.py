# backend/supplier.py
import json
import logging
import math
import os
import random
import re
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests

log = logging.getLogger(__name__)
MOCK = os.getenv("MOCK_MODE", "true").lower() != "false"
BASE = "https://api.smspool.net"
TTL = int(os.getenv("PRICE_TTL", "60"))
MAP_TTL = int(os.getenv("SMSPOOL_MAP_TTL", "3600"))
MARKUP = float(os.getenv("MARKUP", "1.3"))
# SMSPool prices are USD. A new variable name, so an old 5SIM rate can't be reused by mistake.
FX = 1.0 if MOCK else float(os.environ["USD_TO_INR"])
if not MOCK:
    os.environ["SMSPOOL_API_KEY"]  # fail at startup, not at the first sale

CATALOG = json.loads((Path(__file__).parent / "data" / "countries.json").read_text("utf-8"))
_BY_SLUG = {c["slug"]: c for c in CATALOG}
APPS = {"telegram": 1.0, "gmail": 0.6, "youtube": 0.6, "whatsapp": 1.8, "discord": 0.4}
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
_cache, _maps, _unmapped = {}, {}, set()


def find(slug):
    return _BY_SLUG.get(slug)


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s).replace("&", "and")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


_DIALS = Counter(_digits(c["dial_code"]) for c in CATALOG)


def _call(method, path, **data):
    res = requests.request(method, BASE + path, data=data or None, timeout=10,
                           headers={"Authorization": f"Bearer {os.environ['SMSPOOL_API_KEY']}"})
    res.raise_for_status()
    return res.json()


def _list(path):
    """Service or country list, cached for MAP_TTL. A failed refresh keeps the old rows."""
    expires, rows = _maps.get(path, (0, []))
    if expires > time.time():
        return rows
    try:
        fresh = _call("GET", path)
        if not isinstance(fresh, list) or not fresh:
            raise ValueError("empty list")
        rows, expires = fresh, time.time() + MAP_TTL
    except (requests.RequestException, ValueError) as e:
        log.warning("SMSPOOL_LIST_FAILED path=%s error=%s", path, type(e).__name__)
        expires = time.time() + 30
    _maps[path] = (expires, rows)
    return rows


def _service_id(app):
    override = os.getenv(f"SMSPOOL_SERVICE_{app.upper()}")
    if override:
        return override
    rows = _list("/service/retrieve_all")
    for alias in ALIASES[app]:
        # whole name first, then one part of a combined name such as "Google/Gmail"
        for split in (lambda n: [n], lambda n: re.split(r"[/,|()]", n)):
            hits = [r for r in rows if alias in map(_norm, split(str(r.get("name", ""))))]
            if hits:
                _unmapped.discard(app)
                return str(min(hits, key=lambda r: len(str(r["name"])))["ID"])
    if rows and app not in _unmapped:  # once per process, not on every quote
        _unmapped.add(app)
        log.warning("SMSPOOL_SERVICE_UNMAPPED app=%s set SMSPOOL_SERVICE_%s=<ID>", app, app.upper())
    return None


def _country_id(country):
    rows = _list("/country/retrieve_all")
    names = {_norm(country["name"]), _norm(country["slug"])}
    for group in SYNONYMS:
        if names & group:
            names |= group
    hit = next((r for r in rows if _norm(r.get("name", "")) in names), None)
    if not hit:  # dial code, only when it points to exactly one country on both sides
        code = _digits(country["dial_code"])
        same = [r for r in rows if _digits(r.get("cc")) == code]
        if len(same) == 1 and _DIALS[code] == 1:
            hit = same[0]
    return str(hit["ID"]) if hit else None


def _price(cid, sid):
    hit = _cache.get((cid, sid))
    if hit and hit[0] > time.time():
        return hit[1]
    offer = None
    try:
        data = _call("POST", "/request/price", country=cid, service=sid)
        cost = float(data["price"])
        if cost > 0:
            try:
                rate = float(data.get("success_rate"))
            except (TypeError, ValueError):
                rate = None
            offer = {"cost": cost, "rate": rate}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        pass
    _cache[(cid, sid)] = (time.time() + TTL, offer)
    return offer


def quote(country):
    offers = {}
    if not MOCK:
        cid = _country_id(country)
        ids = {app: cid and _service_id(app) for app in APPS}
        with ThreadPoolExecutor(len(APPS)) as pool:
            offers = dict(zip(ids, pool.map(lambda sid: _price(cid, sid) if sid else None, ids.values())))
    quotes = {}
    for app, factor in APPS.items():
        entry = {"price": round(country["mock_price_inr"] * factor), "in_stock": MOCK,
                 "success_rate": country["success_rate"] if MOCK else None}
        best = offers.get(app)
        if best:
            entry = {"price": math.ceil(best["cost"] * FX * MARKUP), "in_stock": True,
                     "success_rate": best["rate"], "cost": best["cost"]}
        quotes[app] = entry
    return quotes


def buy(country_slug, app, max_cost):
    country = find(country_slug)
    if MOCK:
        return {"ref": "mock", "phone": f"{country['dial_code']} 00000 {random.randrange(10**5):05d}"}
    cid, sid = _country_id(country), _service_id(app)
    if not (cid and sid and max_cost):
        raise RuntimeError("Unmapped or uncapped purchase refused")
    data = _call("POST", "/purchase/sms", country=cid, service=sid, max_price=max_cost, pricing_option=0)
    if not data.get("success"):
        log.warning("SMSPOOL_PURCHASE_FAILED country=%s app=%s message=%s",
                    country_slug, app, data.get("message"))
        raise RuntimeError("Purchase refused")
    number = data.get("number") or f"{data.get('cc', '')}{data['phonenumber']}"
    return {"ref": str(data.get("order_id") or data["orderid"]), "phone": "+" + str(number).lstrip("+")}


def check(ref, age_seconds):
    if MOCK:
        return ("RECEIVED", "739412") if age_seconds > 6 else ("PENDING", None)
    data = _call("POST", "/sms/check", orderid=ref)
    if data.get("sms") not in (None, "", "0", 0):
        return "RECEIVED", str(data["sms"])
    return ("EXPIRED" if int(data.get("status") or 0) in DEAD else "PENDING"), None


def cancel(ref):
    if not MOCK and not _call("POST", "/sms/cancel", orderid=ref).get("success"):
        raise RuntimeError("Cancel refused")
