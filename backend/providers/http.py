import requests
from .base import BaseProvider


class HTTPProvider(BaseProvider):
    """Generic JSON contract. Point base_url at any API or shim that implements it (see README)."""

    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps = apps

    def validate(self):
        super().validate()
        if not self.base_url.startswith("https://"):
            raise RuntimeError(f"Provider {self.id} needs an https base_url")

    def _call(self, path, method="POST", **data):
        res = requests.request(method, self.base_url + path, json=data or None, timeout=8,
                               headers={"Authorization": f"Bearer {self.api_key}"})
        res.raise_for_status()
        return res.json()

    def quote(self, country):
        out = {}
        for app in self.apps:
            try:
                d = self._call("/quote", country=country["slug"], dial_code=country["dial_code"], app=app)
                if d.get("in_stock", True) and float(d["cost"]) > 0:
                    out[app] = {"cost": float(d["cost"]), "rate": d.get("rate")}
            except (requests.RequestException, ValueError, KeyError, TypeError):
                continue
        return out

    def buy(self, country, app, max_cost):
        d = self._call("/buy", country=country["slug"], app=app, max_cost=max_cost)
        return {"ref": str(d["ref"]), "phone": str(d["phone"])}

    def check(self, ref, age_seconds):
        d = self._call("/check", ref=ref)
        state = d.get("state")
        return (state if state in ("RECEIVED", "EXPIRED") else "PENDING"), d.get("code")

    def cancel(self, ref):
        if self._call("/cancel", ref=ref).get("ok") is not True:
            raise RuntimeError("Cancel refused")

    def health(self):
        return bool(self._call("/health", "GET"))
