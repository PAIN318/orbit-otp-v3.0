import re
import time
from typing import Any

SERVICE_ALIASES: dict[str, tuple[str, ...]] = {
    "gmail": ("gmail", "google", "google voice", "google / gmail", "googlemail"),
    "discord": ("discord", "discordapp"),
    "whatsapp": ("whatsapp", "wa"),
    "telegram": ("telegram", "tg"),
    "youtube": ("youtube", "yt", "google"),
}

_SERVICE_CACHE: dict[str, Any] = {"expires_at": 0.0, "by_alias": {}, "raw": []}
_UNMAPPED_LOGGED: set[str] = set()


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


def resolve_smspool_service(
    app_slug: str,
    country_code: str,
    fetch_services_fn,
    ttl_seconds: int = 900,
) -> dict[str, Any] | None:
    slug = app_slug.strip().lower()
    now = time.monotonic()

    if now >= _SERVICE_CACHE["expires_at"] or not _SERVICE_CACHE["by_alias"]:
        raw_services = fetch_services_fn() or []
        _SERVICE_CACHE["raw"] = raw_services
        _SERVICE_CACHE["by_alias"] = _index_smspool_services(raw_services)
        _SERVICE_CACHE["expires_at"] = now + ttl_seconds
        _UNMAPPED_LOGGED.clear()

    by_alias: dict[str, dict[str, Any]] = _SERVICE_CACHE["by_alias"]
    candidates = SERVICE_ALIASES.get(slug, (slug,))

    # 1. Exact normalized match against aliases
    for alias in candidates:
        norm = _norm_service_name(alias)
        if norm in by_alias:
            return by_alias[norm]

    # 2. Substring/token fallback (e.g. "google / gmail" contains "google")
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
