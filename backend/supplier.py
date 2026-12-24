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
MARKUP = float(os.getenv("MARKUP", "1.5"))
# INR per 1 unit of SMSPool balance (USD). No default when live: never guess it.
FX = 1.0 if MOCK else float(os.environ["SUPPLIER_TO_INR"])

CATALOG = json.loads((Path(__file__).parent / "data" / "countries.json").read_text("utf-8"))
_BY_SLUG = {c["slug"]: c for c in CATALOG}
APPS = {"telegram": 1.0, "gmail": 0.6, "youtube": 0.6, "whatsapp": 1.8, "discord": 0.4}
_cache = {}
_country_map = {}

# SMSPool service IDs confirmed in your logs; Gmail/YouTube/Discord can be added once checked.
SERVICE_ID = {
    "telegram": "987",
    "whatsapp": "1812",
}
SERVICE_FALLBACK = {
    "gmail": "google",
    "youtube": "google",
    "discord": "discord",
}


def find(slug):
    return _BY_SLUG.get(slug)


def _key():
    return os.environ["SMSPOOL_API_KEY"]


def _post(path, **data):
    data["key"] = _key()
    res = requests.post(BASE + path, data=data, timeout=15)
    res.raise_for_status()
    payload = res.json()
    if isinstance(payload, dict) and payload.get("success") == 0:
        raise RuntimeError(payload.get("message") or "SMSPool API error")
    return payload


def _load_country_map():
    if _country_map:
        return _country_map
    try:
        res = requests.post(
            f"{BASE}/country/retrieve_all",
            data={"key": _key()},
            timeout=15,
        )
        res.raise_for_status()
        rows = res.json()
        if isinstance(rows, list):
            for row in rows:
                cid = str(row.get("ID") or row.get("id") or "")
                name = str(row.get("name") or "").strip().lower()
                short = str(row.get("short_name") or "").strip().lower()
                if cid and name:
                    _country_map[name] = cid
                if cid and short:
                    _country_map[short] = cid
    except (requests.RequestException, ValueError, TypeError, AttributeError):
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
        svc = SERVICE_ID.get(app) or SERVICE_FALLBACK.get(app, app)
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


def buy(slug, app, max_cost):
    if MOCK:
        return {"ref": "mock", "phone": f"{find(slug)['dial_code']} 00000 {random.randrange(10**5):05d}"}
    country = find(slug) or {"slug": slug}
    svc = SERVICE_ID.get(app) or SERVICE_FALLBACK.get(app, app)
    data = _post(
        "/purchase/sms",
        country=_country_id(country),
        service=svc,
        pricing_option=0,
        max_price=max_cost,
    )
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    ref = str(data.get("order_id") or data.get("id"))
    phone = str(data.get("phonenumber") or data.get("phone") or "")
    return {"ref": ref, "phone": phone}


def check(ref, age):
    if MOCK:
        return ("RECEIVED", "739412") if age > 6 else ("PENDING", None)
    data = _post("/sms/check", orderid=ref)
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    sms = data.get("sms")
    if sms:
        return "RECEIVED", str(sms)
    status = data.get("status")
    if status == 3:
        return "RECEIVED", str(sms or "")
    if status in (5, 6):
        return "EXPIRED", None
    return "PENDING", None


def cancel(ref):
    if not MOCK:
        _post("/sms/cancel", orderid=ref)
