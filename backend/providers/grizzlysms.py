"""GrizzlySMS adapter. PROVIDER_GRIZZLYSMS_TYPE=backend.providers.grizzlysms:GrizzlySms"""
import logging
import re
from concurrent.futures import ThreadPoolExecutor
import requests
from .base import BaseProvider

log = logging.getLogger(__name__)
API = "https://api.grizzlysms.com/stubs/handler_api.php"
SERVICES = {"whatsapp": "wa", "telegram": "tg", "google": "go", "gmail": "go", "youtube": "go", "discord": "ds"}
FALLBACK_IDS = {"india": "22", "usa": "187", "england": "16"}  # SMS-Activate numbering
ALIASES = {"usa": ("usa", "unitedstates"), "england": ("unitedkingdom", "england")}


def _norm(text):
    return re.sub("[^a-z]", "", str(text).lower())


class GrizzlySms(BaseProvider):
    def __init__(self, pid, cfg, apps, catalog):
        super().__init__(pid, cfg)
        self.apps, self.countries = apps, None

    def _call(self, action, **params):
        # The key travels in the query string, so never log the URL or a requests exception message.
        try:
            res = requests.get(API, params={"api_key": self.api_key, "action": action, **params}, timeout=7)
        except requests.RequestException as e:
            raise RuntimeError(f"Grizzly {action}: {type(e).__name__}") from None
        if res.status_code != 200:
            raise RuntimeError(f"Grizzly {action}: HTTP {res.status_code}")
        try:
            return res.json()
        except ValueError:
            return res.text.strip()

    def _country_id(self, country):
        if self.countries is None:
            try:
                data = self._call("getCountries")
                rows = data.items() if isinstance(data, dict) else ((r["id"], r) for r in data)
                self.countries = {_norm(r.get("eng", "")): str(r.get("id", key)) for key, r in rows}
            except Exception as e:
                log.warning("GRIZZLY_COUNTRIES %.150s", e)
        slug = country["slug"].lower()
        for name in ALIASES.get(slug, (slug, country["name"])):
            found = (self.countries or {}).get(_norm(name))
            if found:
                return found
        return FALLBACK_IDS.get(slug)

    def _price(self, cid, code):
        try:
            data = self._call("getPrices", country=cid, service=code)
            offer = data[cid][code]
            cost, count = float(offer["cost"]), int(offer["count"])
        except Exception as e:
            log.warning("GRIZZLY_QUOTE country=%s service=%s error=%.150s", cid, code, e)
            return None
        return {"cost": cost, "rate": None} if cost > 0 and count > 0 else None

    def quote(self, country):
        cid = self._country_id(country)
        if not cid:
            log.warning("GRIZZLY_NO_COUNTRY slug=%s", country["slug"])
            return {}
        codes = sorted({SERVICES[a] for a in self.apps if a in SERVICES})
        with ThreadPoolExecutor(len(codes)) as pool:
            found = dict(zip(codes, pool.map(lambda c: self._price(cid, c), codes)))
        return {a: found[SERVICES[a]] for a in self.apps if found.get(SERVICES.get(a))}

    def buy(self, country, app, max_cost):
        if not max_cost or max_cost <= 0:
            raise RuntimeError("Uncapped purchase refused")
        cid = self._country_id(country)
        if not cid:
            raise RuntimeError("Unknown country")
        # getNumberV2 is getNumber with a JSON reply that includes the price paid
        data = self._call("getNumberV2", service=SERVICES[app], country=cid, maxPrice=max_cost)
        if not isinstance(data, dict) or "activationId" not in data:
            raise RuntimeError(f"Grizzly refused: {str(data)[:80]}")
        ref = str(data["activationId"])
        log.warning("GRIZZLY_BOUGHT ref=%s cost=%s currency=%s", ref, data.get("activationCost"), data.get("currency"))
        if float(data.get("activationCost") or 0) > max_cost + 1e-9:
            self.cancel(ref)
            raise RuntimeError("Price above cap")
        return {"ref": ref, "phone": "+" + str(data["phoneNumber"]).lstrip("+")}

    def check(self, ref, age_seconds):
        status = str(self._call("getStatus", id=ref))
        if status.startswith("STATUS_OK:"):
            return "RECEIVED", status.split(":", 1)[1]
        return ("EXPIRED" if status == "STATUS_CANCEL" else "PENDING"), None

    def cancel(self, ref):
        reply = str(self._call("setStatus", id=ref, status=8))
        if reply != "ACCESS_CANCEL":
            raise RuntimeError(f"Cancel refused: {reply[:80]}")

    def health(self):
        reply = str(self._call("getBalance"))
        return reply.startswith("ACCESS_BALANCE:") and float(reply.split(":")[1]) > 0
