import math
import time
from concurrent.futures import Future, ThreadPoolExecutor


class BaseProvider:
    """One instance per configured provider. quote() returns {app: {"cost", "rate"}} for in-stock apps."""

    def __init__(self, pid, cfg):
        self.id = pid
        self.label = cfg.get("label") or pid.title()
        self.enabled = str(cfg.get("enabled", "true")).lower() not in ("false", "0", "no")
        self.priority = int(cfg.get("priority", 100))
        self.fx = float(cfg.get("usd_to_inr") or 0)
        self.markup = float(cfg.get("markup") or 1.3)
        self.api_key = cfg.get("api_key", "")
        self.base_url = str(cfg.get("base_url", "")).rstrip("/")
        self.cfg = cfg
        self.pool = ThreadPoolExecutor(4)  # per provider: a hung one only starves itself
        self.cache, self.pending = {}, {}

    def validate(self):
        if not self.api_key or self.fx <= 0 or self.markup <= 0:
            raise RuntimeError(f"Provider {self.id} needs api_key, usd_to_inr and markup")

    def price_inr(self, cost):
        return math.ceil(cost * self.fx * self.markup)

    def fetch(self, country, ttl):
        """Cached quote as a future. Concurrent callers share one upstream request."""
        key = country["slug"]
        hit = self.cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
        job = self.pending.get(key)
        if not job or job.done():
            job = self.pending[key] = self.pool.submit(self._load, country, ttl)
        return job

    def _load(self, country, ttl):
        try:
            data = self.quote(country)
        except Exception:
            data, ttl = {}, min(ttl, 10)
        done = Future()
        done.set_result(data)
        self.cache[country["slug"]] = (time.time() + ttl, done)
        return data

    def quote(self, country): raise NotImplementedError
    def buy(self, country, app, max_cost): raise NotImplementedError
    def check(self, ref, age_seconds): raise NotImplementedError
    def cancel(self, ref): raise NotImplementedError
    def health(self): return True
