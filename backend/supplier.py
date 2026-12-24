# backend/supplier.py
import hashlib
import os
import re
import time
from typing import Any
import requests

env = os.getenv

MOCK = env("MOCK_MODE", "true").strip().lower() in ("1", "true", "yes", "on")
SMSPOOL_API_KEY = env("SMSPOOL_API_KEY", "").strip()
SUPPLIER_TO_INR = float(env("SUPPLIER_TO_INR", "92"))
MARKUP = float(env("MARKUP", "1.35"))
PRICE_TTL = int(env("PRICE_TTL", "30"))
SERVICE_TTL = int(env("SMSPOOL_SERVICE_TTL", "900"))
SMSPOOL_BASE = "https://api.smspool.net"

APPS: tuple[str, ...] = ("whatsapp", "telegram", "gmail", "discord", "youtube")

CATALOG: list[dict[str, Any]] = [
    {"slug": "india", "name": "India", "code": "+91", "cc": "IN", "lat": 20.5937, "lon": 78.9629, "base": 25},
    {"slug": "usa", "name": "United States", "code": "+1", "cc": "US", "lat": 37.0902, "lon": -95.7129, "base": 30},
    {"slug": "malaysia", "name": "Malaysia", "code": "+60", "cc": "MY", "lat": 4.2105, "lon": 101.9758, "base": 22},
    {"slug": "uk", "name": "United Kingdom", "code": "+44", "cc": "GB", "lat": 55.3781, "lon": -3.4360, "base": 28},
]

SERVICE_ALIASES: dict[str, tuple[str, ...]] = {
    "gmail": ("gmail", "google", "google voice", "google / gmail", "googlemail"),
    "discord": ("discord", "discordapp"),
    "whatsapp": ("whatsapp", "wa"),
    "telegram": ("telegram", "tg"),
    "youtube": ("youtube", "yt", "google"),
}

_SERVICE_CACHE: dict[str, Any] = {"expires_at": 0.0, "by_alias": {}, "raw": []}
_UNMAPPED_LOGGED: set[str] = set()
_QUOTE_CACHE: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
_ORDERS: dict[str, dict[str, Any]] = {}


def find(slug: str | None) -> dict[str, Any] | None:
    if not slug:
        return None
    target = slug.strip().lower()
    for c in CATALOG:
        if c["slug"] == target:
            return c
    return None


def _norm_service_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.strip().lower()).strip()


def _index_smspool_services(services: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for item in services:
        if not isinstance(item, dict):
            continue
        for key in ("name", "service", "title", "slug"):
            raw_name = item.get(key)
            if isinstance(raw_name, str) and raw_name.strip():
                norm = _norm_service_name(raw_name)
                indexed.setdefault(norm, item)
    return indexed


def _fetch_smspool_services() -> list[dict[str, Any]]:
    if not SMSPOOL_API_KEY:
        return []
    res = requests.post(
        f"{SMSPOOL_BASE}/service/retrieve_all",
        data={"key": SMSPOOL_API_KEY},
        timeout=15,
    )
    res.raise_for_status()
    data = res.json()
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("data", "services", "list"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def resolve_smspool_service(
    app_slug: str,
    country_code: str,
    fetch_services_fn=_fetch_smspool_services,
    ttl_seconds: int = SERVICE_TTL,
) -> dict[str, Any] | None:
    slug = app_slug.strip().lower()
    now = time.monotonic()

    if now >= _SERVICE_CACHE["expires_at"] or not _SERVICE_CACHE["by_alias"]:
        try:
            raw_services = fetch_services_fn() or []
        except Exception:
            raw_services = _SERVICE_CACHE["raw"] or []
        _SERVICE_CACHE["raw"] = raw_services
        _SERVICE_CACHE["by_alias"] = _index_smspool_services(raw_services)
        _SERVICE_CACHE["expires_at"] = now + ttl_seconds
        _UNMAPPED_LOGGED.clear()

    by_alias: dict[str, dict[str, Any]] = _SERVICE_CACHE["by_alias"]
    candidates = SERVICE_ALIASES.get(slug, (slug,))

    for alias in candidates:
        norm = _norm_service_name(alias)
        if norm in by_alias:
            return by_alias[norm]

    for norm, service_obj in by_alias.items():
        tokens = set(norm.split())
        for alias in candidates:
            norm_alias = _norm_service_name(alias)
            if norm_alias and (norm_alias in norm or norm_alias in tokens):
                return service_obj

    warn_key = f"{country_code}:{slug}"
    if warn_key not in _UNMAPPED_LOGGED:
        _UNMAPPED_LOGGED.add(warn_key)
        sample_names = sorted(by_alias.keys())[:25]
        print(
            f"SMSPOOL_SERVICE_UNMAPPED {country_code} {slug} "
            f"candidates={candidates} sample_services={sample_names}"
        )
    return None


def _extract_service_id(svc: dict[str, Any] | None) -> str | None:
    if not svc:
        return None
    for k in ("ID", "id", "service_id", "code"):
        val = svc.get(k)
        if val is not None and str(val).strip():
            return str(val).strip()
    return None


def _smspool_price_quote(country_cc: str, service_id: str) -> tuple[bool, float, int]:
    res = requests.post(
        f"{SMSPOOL_BASE}/request/price",
        data={"key": SMSPOOL_API_KEY, "country": country_cc, "service": service_id},
        timeout=15,
    )
    res.raise_for_status()
    data = res.json() if res.content else {}
    if not isinstance(data, dict):
        return False, 0.0, 0
    raw_price = data.get("price")
    try:
        usd_cost = float(raw_price)
    except (TypeError, ValueError):
        usd_cost = 0.0
    stock_raw = data.get("amount", data.get("stock", data.get("count", 0)))
    try:
        stock = int(float(stock_raw))
    except (TypeError, ValueError):
        stock = 1 if usd_cost > 0 else 0
    in_stock = stock > 0 and usd_cost > 0
    inr_price = max(1, round(usd_cost * SUPPLIER_TO_INR * MARKUP)) if in_stock else 0
    return in_stock, usd_cost, in_stock and inr_price or 0


def quote(country: dict[str, Any]) -> dict[str, dict[str, Any]]:
    slug = country["slug"]
    now = time.monotonic()
    cached = _QUOTE_CACHE.get(slug)
    if cached and now < cached[0]:
        return cached[1]

    out: dict[str, dict[str, Any]] = {}
    if MOCK or not SMSPOOL_API_KEY:
        base = int(country.get("base", 25))
        for idx, app in enumerate(APPS):
            price = base + idx * 4
            out[app] = {"in_stock": True, "price": price, "cost": round(price / max(SUPPLIER_TO_INR, 1), 4)}
    else:
        cc = country.get("cc", slug.upper())
        for app in APPS:
            svc = resolve_smspool_service(app, slug)
            svc_id = _extract_service_id(svc)
            if not svc_id:
                out[app] = {"in_stock": False, "price": 0, "cost": 0.0}
                continue
            try:
                in_stock, cost, price = _smspool_price_quote(cc, svc_id)
            except Exception:
                in_stock, cost, price = False, 0.0, 0
            out[app] = {"in_stock": in_stock, "price": price, "cost": cost}

    _QUOTE_CACHE[slug] = (now + PRICE_TTL, out)
    return out


def buy(country_slug: str, app: str, max_cost: Any = None) -> dict[str, str]:
    country = find(country_slug) or {"slug": country_slug, "code": "+91", "cc": country_slug.upper()}
    if MOCK or not SMSPOOL_API_KEY:
        digest = hashlib.sha256(f"{country_slug}:{app}:{time.time()}".encode()).hexdigest()[:12]
        ref = f"mock_{digest}"
        phone = f"{country.get('code', '+91')}9{digest[:9]}"
        _ORDERS[ref] = {"created": time.time(), "mock": True, "code": None}
        return {"ref": ref, "phone": phone}

    svc = resolve_smspool_service(app, country_slug)
    svc_id = _extract_service_id(svc)
    if not svc_id:
        raise RuntimeError(f"Unmapped SMSPool service for {app}")

    payload: dict[str, Any] = {
        "key": SMSPOOL_API_KEY,
        "country": country.get("cc", country_slug.upper()),
        "service": svc_id,
    }
    if max_cost is not None:
        payload["max_price"] = max_cost

    res = requests.post(f"{SMSPOOL_BASE}/purchase/sms", data=payload, timeout=20)
    res.raise_for_status()
    data = res.json()
    if str(data.get("success", "1")) == "0":
        raise RuntimeError(data.get("message") or "SMSPool purchase failed")
    ref = str(data.get("order_id") or data.get("id") or "")
    phone = str(data.get("phonenumber") or data.get("number") or "")
    if not ref or not phone:
        raise RuntimeError("Incomplete SMSPool purchase response")
    _ORDERS[ref] = {"created": time.time(), "mock": False, "code": None}
    return {"ref": ref, "phone": phone}


def check(ref: str, age_seconds: float) -> tuple[str, str | None]:
    meta = _ORDERS.get(ref)
    if meta and meta.get("mock"):
        if age_seconds >= 12:
            return "RECEIVED", "482910"
        return "PENDING", None

    if MOCK or not SMSPOOL_API_KEY:
        return "PENDING", None

    res = requests.post(
        f"{SMSPOOL_BASE}/sms/check",
        data={"key": SMSPOOL_API_KEY, "orderid": ref},
        timeout=15,
    )
    res.raise_for_status()
    data = res.json()
    status_val = str(data.get("status", "")).lower()
    sms_code = data.get("sms") or data.get("code")
    if sms_code:
        return "RECEIVED", str(sms_code)
    if status_val in ("3", "completed", "done"):
        return "RECEIVED", str(sms_code or "")
    if status_val in ("2", "expired", "cancelled", "canceled", "refunded"):
        return "EXPIRED", None
    return "PENDING", None


def cancel(ref: str) -> None:
    meta = _ORDERS.pop(ref, None)
    if (meta and meta.get("mock")) or MOCK or not SMSPOOL_API_KEY:
        return
    res = requests.post(
        f"{SMSPOOL_BASE}/sms/cancel",
        data={"key": SMSPOOL_API_KEY, "orderid": ref},
        timeout=15,
    )
    res.raise_for_status()
