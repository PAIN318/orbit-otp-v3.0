"""Builds providers from PROVIDERS_FILE, PROVIDERS_JSON and PROVIDER_<NAME>_<FIELD> (later wins)."""
import importlib
import json
import os
import re
from .base import BaseProvider
from .http import HTTPProvider
from .mock import MockProvider
from .smspool import SMSPool

TYPES = {"smspool": SMSPool, "http": HTTPProvider}
FIELD = re.compile(r"PROVIDER_([A-Z0-9_]+?)_(ENABLED|TYPE|LABEL|API_KEY|BASE_URL|PRIORITY|USD_TO_INR|MARKUP|MOCK_FACTOR)$")


def configs():
    out = {}
    path = os.getenv("PROVIDERS_FILE")
    texts = [open(path, encoding="utf-8").read()] if path else []
    texts.append(os.getenv("PROVIDERS_JSON") or "[]")
    for text in texts:
        for item in json.loads(text):
            out.setdefault(item["id"].lower(), {}).update(item)
    for key, value in os.environ.items():
        m = FIELD.match(key)
        if m and value:
            out.setdefault(m[1].lower(), {})[m[2].lower()] = value
    # Existing SMSPool variables keep working with no new configuration.
    if not out or "smspool" in out or os.getenv("SMSPOOL_API_KEY"):
        old = {"api_key": os.getenv("SMSPOOL_API_KEY"), "usd_to_inr": os.getenv("USD_TO_INR"),
               "markup": os.getenv("MARKUP"), "label": "SMSPool"}
        out["smspool"] = {**{k: v for k, v in old.items() if v}, **out.get("smspool", {})}
    return out


def build(mock, apps, catalog):
    registry = {}
    for pid, cfg in configs().items():
        if cfg.get("api_key_env"):
            cfg.setdefault("api_key", os.getenv(cfg["api_key_env"], ""))
        kind = cfg.get("type") or ("smspool" if pid == "smspool" else "http")
        if mock:
            cls = MockProvider
        elif ":" in kind:  # custom adapter, "package.module:ClassName"
            module, name = kind.split(":")
            cls = getattr(importlib.import_module(module), name)
        else:
            cls = TYPES[kind]
        provider = cls(pid, cfg, apps, catalog)
        if provider.enabled:
            provider.validate()
        registry[pid] = provider  # disabled ones stay, so their open orders can still be checked
    return registry
