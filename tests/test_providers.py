import os, tempfile, unittest
os.environ.update(MOCK_MODE="true", DB_PATH=tempfile.mktemp(), PANEL_KEY="k", SMSPOOL_API_KEY="x",
                  PROVIDER_CHEAP_MOCK_FACTOR="0.5", PROVIDER_DEAD_MOCK_FACTOR="1")
from backend.app import app
from backend import store, supplier


class Providers(unittest.TestCase):
    def test_sort_buy_route_cancel(self):
        def boom(country): raise OSError
        supplier.registry()["dead"].quote = boom
        calls = []
        for p in supplier.registry().values():
            p.cancel = lambda ref, pid=p.id: calls.append(pid)
        c = app.test_client()
        slug = supplier.CATALOG[0]["slug"]
        res = c.get(f"/api/quote/{slug}")
        offers = res.json["telegram"]["offers"]
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        self.assertEqual([o["provider_id"] for o in offers], ["cheap", "smspool", "dead"])
        self.assertFalse(offers[-1]["in_stock"])
        self.assertNotIn("max_cost", offers[0])
        t = c.post("/api/auth/register", json={"username": "alice", "password": "password123"}).json["token"]
        h = {"Authorization": f"Bearer {t}"}
        store.adjust("alice", 100000, "seed")
        base = {"country": slug, "app": "telegram"}
        for offer, extra in ((offers[0], {}), (offers[1], {"provider_id": "smspool"})):
            r = c.post("/api/buy", json={**base, "price": offer["price_inr"], **extra}, headers=h)
            self.assertEqual(r.status_code, 201)
            self.assertEqual(c.post(f"/api/cancel/{r.json['id']}", headers=h).status_code, 200)
            self.assertEqual(c.post(f"/api/cancel/{r.json['id']}", headers=h).status_code, 409)
        self.assertEqual(calls, ["cheap", "smspool"])
        self.assertEqual(c.get("/api/me", headers=h).json["user"]["balance_inr"], 100000)
        bad = {**base, "price": 1, "provider_id": "cheap"}
        self.assertEqual(c.post("/api/buy", json=bad, headers=h).status_code, 409)


if __name__ == "__main__":
    unittest.main()
