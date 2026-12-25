# backend/supplier.py
import json
import logging
import os
import time
from concurrent.futures import wait
from pathlib import Path
from . import providers

log = logging.getLogger(__name__)
MOCK = os.getenv("MOCK_MODE", "true").lower() != "false"
TTL = int(os.getenv("PRICE_TTL", "60"))
TIMEOUT = float(os.getenv("QUOTE_TIMEOUT", "8"))

CATALOG = json.loads((Path(__file__).parent / "data" / "countries.json").read_text("utf-8"))
_BY_SLUG = {c["slug"]: c for c in CATALOG}
APPS = {"telegram": 1.0, "gmail": 0.6, "youtube": 0.6, "whatsapp": 1.8, "discord": 0.4}


def find(slug):
    return _BY_SLUG.get(slug)


def _mtime():
    path = os.getenv("PROVIDERS_FILE")
    return os.path.getmtime(path) if path and os.path.exists(path) else 0


def reload():
    """Swap the registry only if the whole new config is valid."""
    global _registry, _stamp
    stamp = _mtime()
    _registry, _stamp = providers.build(MOCK, APPS, CATALOG), stamp


reload()  # a bad config fails at startup, not at the first sale


def registry():
    global _stamp
    if _mtime() != _stamp:  # each Gunicorn worker notices a changed file itself
        try:
            reload()
        except Exception as e:
            _stamp = _mtime()
            log.warning("PROVIDER_RELOAD_FAILED error=%s", type(e).__name__)
    return _registry


def quote(country):
    active = [p for p in registry().values() if p.enabled]
    jobs = {p: p.fetch(country, TTL) for p in active}
    done, _ = wait(jobs.values(), timeout=TIMEOUT)
    results = {p: job.result() if job in done else {} for p, job in jobs.items()}
    quotes = {}
    for app, factor in APPS.items():
        offers = []
        for p, found in results.items():
            offer = found.get(app)
            try:
                price = p.price_inr(offer["cost"]) if offer else None
            except (KeyError, TypeError, ValueError, OverflowError):
                price = None
            offers.append({"provider_id": p.id, "provider_name": p.label, "price_inr": price,
                           "in_stock": price is not None, "max_cost": offer["cost"] if price is not None else None,
                           "eta_or_score": offer.get("rate") if offer else None, "priority": p.priority})
        offers.sort(key=lambda o: (not o["in_stock"], o["price_inr"] or 0, o["priority"], o["provider_id"]))
        for o in offers:
            del o["priority"]
        best = offers[0] if offers and offers[0]["in_stock"] else None
        quotes[app] = {"price": best["price_inr"] if best else round(country["mock_price_inr"] * factor),
                       "in_stock": bool(best), "success_rate": best["eta_or_score"] if best else None,
                       "offers": offers, **({"cost": best["max_cost"]} if best else {})}
    return quotes


def _get(provider_id):
    return registry()[provider_id or "smspool"]  # rows from before this change are SMSPool orders


def buy(country_slug, app, max_cost, provider_id=None):
    if not max_cost:
        raise RuntimeError("Uncapped purchase refused")
    p = _get(provider_id)
    if not p.enabled:
        raise RuntimeError("Provider disabled")
    return p.buy(find(country_slug), app, max_cost)


def check(ref, age_seconds, provider_id=None):
    return _get(provider_id).check(ref, age_seconds)


def cancel(ref, provider_id=None):
    _get(provider_id).cancel(ref)


def health():
    out = []
    for p in registry().values():
        try:
            ok = bool(p.health())
        except Exception:
            ok = False
        out.append({"provider_id": p.id, "enabled": p.enabled, "healthy": ok})
    return out
