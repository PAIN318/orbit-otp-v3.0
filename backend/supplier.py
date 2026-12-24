# backend/supplier.py
import json
import math
import os
import random
import time
from pathlib import Path
import requests

MOCK = os.getenv("MOCK_MODE", "true").lower() != "false"
BASE = "https://api.smspool.net"
TTL = int(os.getenv("PRICE_TTL", "60"))
MAP_TTL = int(os.getenv("MAP_TTL", "3600"))
MARKUP = float(os.getenv("MARKUP", "1.5"))
# INR per 1 unit of SMSPool balance (USD). No default when live: never guess it.
FX = 1.0 if MOCK else float(os.environ["SUPPLIER_TO_INR"])

CATALOG = json.loads((Path(__file__).parent / "data" / "countries.json").read_text("utf-8"))
_BY_SLUG = {c["slug"]: c for c in CATALOG}
APPS = {"telegram": 1.0, "gmail": 0.6, "youtube": 0.6, "whatsapp": 1.8, "discord": 0.4}

_cache = {}
_country_map = {}
_country_map_exp = 0.0
_service_map = {}
_service_map_exp = 0.0
_unmapped_logged = set()

# Confirmed numeric IDs + optional aliases; anything else falls back to /service/retrieve_all.
SERVICE_ID = {
    "telegram": "987",
    "whatsapp": "1812",
}
SERVICE_ALIASES = {
    "gmail": ("google", "gmail"),
    "youtube": ("youtube", "google"),
    "discord": ("discord",),
    "telegram": ("telegram",),
    "whatsapp": ("whatsapp",),
}


def find(slug):
    return _BY_SLUG.get(slug)


def _key():
    return os.environ["SMSPOOL_API_KEY"]


def _post(path, **data):
    payload_in = {k: v for k, v in data.items() if v is not None}
    payload_in["key"] = _key()
    res = requests.post(BASE + path, data=payload_in, timeout=15)
    res.raise_for_status()
    payload = res.json()
    if isinstance(payload, dict) and payload.get("success") == 0:
        raise RuntimeError(payload.get("message") or "SMSPool API error")
    return payload


def _load_country_map():
    global _country_map, _country_map_exp
    now = time.time()
    if _country_map and _country_map_exp > now:
        return _country_map
    try:
        rows = _post("/country/retrieve_all")
        if isinstance(rows, list):
            parsed = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                cid = str(row.get("ID") or row.get("id") or "").strip()
                if not cid:
                    continue
                for field in ("name", "short_name", "code"):
                    val = str(row.get(field) or "").strip().lower()
                    if val:
                        parsed[val] = cid
            if parsed:
                _country_map = parsed
                _country_map_exp = now + MAP_TTL
    except (requests.RequestException, ValueError, RuntimeError, TypeError):
        pass
    return _country_map


def _country_id(country):
    if country.get("smspool_id"):
        return str(country["smspool_id"])
    cmap = _load_country_map()
    return (
        cmap.get(str(country.get("name", "")).strip().lower())
        or cmap.get(str(country.get("slug", "")).strip().lower())
        or str(country.get("id") or country["slug"])
    )


def _load_service_map():
    global _service_map, _service_map_exp
    now = time.time()
    if _service_map and _service_map_exp > now:
        return _service_map
    try:
        rows = _post("/service/retrieve_all")
        if isinstance(rows, list):
            parsed = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                sid = str(row.get("ID") or row.get("id") or "").strip()
                name = str(row.get("name") or "").strip().lower()
                if sid and name:
                    parsed[name] = sid
            if parsed:
                _service_map = parsed
                _service_map_exp = now + MAP_TTL
    except (requests.RequestException, ValueError, RuntimeError, TypeError):
        pass
    return _service_map


def _service_id(app):
    if app in SERVICE_ID and SERVICE_ID[app]:
        return str(SERVICE_ID[app])
    smap = _load_service_map()
    for alias in SERVICE_ALIASES.get(app, (app,)):
        sid = smap.get(alias.lower())
        if sid:
            return sid
    return None


def _best_offer(data):
    rows = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
    best = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            cost = float(row.get("price") or row.get("cost") or 0)
        except (ValueError, TypeError):
            continue
        if cost <= 0:
            continue
        if best is None or cost < best["cost"]:
            best = {
                "cost": cost,
                "pool": row.get("pool"),
                "service_id": row.get("service"),
                "rate": row.get("success_rate"),
            }
    return best


def _prices(country):
    slug = country["slug"]
    hit = _cache.get(slug)
    if hit and hit[0] > time.time():
        return hit[1]
    cid = _country_id(country)
    out = {}
    for app in APPS:
        svc = _service_id(app)
        if not svc:
            key = (slug, app)
            if key not in _unmapped_logged:
                _unmapped_logged.add(key)
                print("SMSPOOL_SERVICE_UNMAPPED", slug, app, cid, flush=True)
            continue
        try:
            data = _post("/request/pricing", country=cid, service=svc)
            offer = _best_offer(data)
            if offer:
                out[app] = offer
        except Exception as exc:
            print("SMSPOOL_PRICE_ERR", slug, app, svc, cid, repr(exc), flush=True)
            continue
    _cache[slug] = (time.time() + TTL, out)
    return out


def quote(country):
    live = {} if MOCK else _prices(country)
    quotes = {}
    for app, factor in APPS.items():
        entry = {
            "price": round(country["mock_price_inr"] * factor),
            "in_stock": MOCK,
            "success_rate": country["success_rate"] if MOCK else None,
        }
        offer = live.get(app)
        if offer:
            entry = {
                "price": math.ceil(offer["cost"] * FX * MARKUP),
                "in_stock": True,
                "success_rate": offer.get("rate"),
                "cost": offer["cost"],
                "pool": offer.get("pool"),
            }
        quotes[app] = entry
    return quotes


def buy(slug, app, max_cost, pool=None):
    if MOCK:
        return {"ref": "mock", "phone": f"{find(slug)['dial_code']} 00000 {random.randrange(10**5):05d}"}
    country = find(slug) or {"slug": slug}
    svc = _service_id(app) or app
    params = {
        "country": _country_id(country),
        "service": svc,
        "pricing_option": 0,
    }
    if max_cost is not None:
        params["max_price"] = max_cost
    if pool is not None:
        params["pool"] = pool
    data = _post("/purchase/sms", **params)
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    ref = str(data.get("order_id") or data.get("id") or "")
    phone = str(data.get("phonenumber") or data.get("phone") or "")
    if not ref:
        raise RuntimeError("SMSPool purchase returned no order_id")
    return {"ref": ref, "phone": phone}


def check(ref, age):
    if MOCK:
        return ("RECEIVED", "739412") if age > 6 else ("PENDING", None)
    data = _post("/sms/check", orderid=ref)
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if not isinstance(data, dict):
        return "PENDING", None
    sms = data.get("sms")
    if sms:
        return "RECEIVED", str(sms)
    status = data.get("status")
    if status == 3:
        return "RECEIVED", ""
    if status in (5, 6):
        return "EXPIRED", None
    return "PENDING", None


def cancel(ref):
    if not MOCK:
        _post("/sms/cancel", orderid=ref)
