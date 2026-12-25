import random
from .base import BaseProvider


class MockProvider(BaseProvider):
    """Stands in for every configured provider while MOCK_MODE is on. No keys, no network."""

    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps, self.factor = apps, float(cfg.get("mock_factor", 1))

    def validate(self):
        pass

    def price_inr(self, cost):
        return round(cost)

    def quote(self, country):
        return {a: {"cost": country["mock_price_inr"] * f * self.factor, "rate": country["success_rate"]}
                for a, f in self.apps.items()}

    def buy(self, country, app, max_cost):
        return {"ref": "mock", "phone": f"{country['dial_code']} 00000 {random.randrange(10**5):05d}"}

    def check(self, ref, age_seconds):
        return ("RECEIVED", "739412") if age_seconds > 6 else ("PENDING", None)

    def cancel(self, ref):
        pass
