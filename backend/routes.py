import hashlib, hmac, os, re, time
from functools import wraps
import requests
from flask import Blueprint, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash
from . import store, supplier

api = Blueprint("api", __name__)
env = os.getenv
ORIGINS = [o.strip().rstrip("/") for o in env("CORS_ORIGINS", "http://localhost:5173").split(",")
           if o.strip() not in ("", "*")]
PANEL_KEY, RZ_ID = env("PANEL_KEY", ""), env("RAZORPAY_KEY_ID", "")
RZ_SECRET, RZ_HOOK = env("RAZORPAY_KEY_SECRET", ""), env("RAZORPAY_WEBHOOK_SECRET", "")
DUMMY = generate_password_hash("timing-equaliser")


@api.before_request
def csrf():
    origin = request.headers.get("Origin")
    if request.method == "POST" and origin and origin not in ORIGINS:
        return {"error": "Origin not allowed"}, 403


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def token():
    head = request.headers.get("Authorization", "")
    return head[7:] if head.startswith("Bearer ") else request.cookies.get("session", "")


def authed(fn):
    @wraps(fn)
    def inner(*args, **kwargs):
        g.user = store.session_user(token()) if token() else None
        if not g.user:
            return {"error": "Sign in to continue"}, 401
        return fn(*args, **kwargs)
    return inner


def profile(uid):
    return dict(store.one("SELECT username,balance_inr FROM users WHERE id=?", uid))


def cookie(res, value, age):
    secure = env("FLASK_ENV") == "production" or request.is_secure
    res.set_cookie("session", value, max_age=age, httponly=True, secure=secure,
                   samesite="None" if secure else "Lax")
    return res


def signed_in(uid, status=200):
    t = store.new_session(uid)
    return cookie(jsonify(token=t, user=profile(uid)), t, store.SESSION_TTL), status


@api.post("/auth/register")
def register():
    name, pw = str(body().get("username", "")), str(body().get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", name) or not 8 <= len(pw) <= 128:
        return {"error": "Use 3-32 letters, digits or _ and a password of 8+ characters"}, 400
    uid = store.create_user(name, generate_password_hash(pw))
    return signed_in(uid, 201) if uid else ({"error": "Username is taken"}, 409)


@api.post("/auth/login")
def login():
    name, pw = str(body().get("username", "")), str(body().get("password", ""))[:128]
    u = store.one("SELECT id,password_hash FROM users WHERE username=?", name)
    ok = check_password_hash(u["password_hash"] if u else DUMMY, pw)
    return signed_in(u["id"]) if u and ok else ({"error": "Wrong username or password"}, 401)


@api.post("/auth/logout")
def logout():
    if token():
        store.revoke(token())
    return cookie(jsonify(ok=True), "", 0)


def refresh(o):
    if o["status"] not in ("PENDING", "CANCELLING"):
        return
    try:
        state, code = supplier.check(o["ref"], time.time() - o["created"], o["provider_id"])
    except Exception:
        return
    if state == "RECEIVED":
        store.set_status(o["id"], o["status"], state, code)
    elif state == "EXPIRED":
        store.refund_order(o["id"], "EXPIRED", ("PENDING", "CANCELLING"))


def settle_orders(uid):
    """Refund abandoned creations and poll open orders, even if the tab was closed."""
    for o in store.rows("SELECT * FROM orders WHERE user_id=? AND status IN"
                        " ('CREATING','PENDING','CANCELLING')", uid):
        if o["status"] == "CREATING" and time.time() - o["created"] > 120:
            store.refund_order(o["id"], "FAILED", ("CREATING",))
        refresh(o)


@api.get("/me")
@authed
def me():
    settle_orders(g.user["id"])
    return {"user": profile(g.user["id"])}


@api.get("/history")
@authed
def history():
    uid = g.user["id"]
    settle_orders(uid)
    return {
        "ledger": [dict(r) for r in store.rows(
            "SELECT id,type,amount,balance_after,created FROM transactions WHERE user_id=?"
            " ORDER BY id DESC LIMIT 50", uid)],
        "orders": [dict(r) for r in store.rows(
            "SELECT id,phone,price,status,code FROM orders WHERE user_id=?"
            " ORDER BY created DESC LIMIT 20", uid)],
    }


@api.get("/catalog")
def catalog():
    return {"countries": supplier.CATALOG, "mock": supplier.MOCK}


@api.get("/quote/<slug>")
def quote(slug):
    country = supplier.find(slug)
    if not country:
        return {"error": "Unknown country"}, 404
    # Wholesale cost stays server-side: publishing it would expose your margin.
    return ({a: {**{k: v for k, v in q.items() if k != "cost"},
                 "offers": [{k: v for k, v in o.items() if k != "max_cost"} for o in q["offers"]]}
             for a, q in supplier.quote(country).items()},
            {"Cache-Control": "no-store"})


def view(oid):
    o = store.one("SELECT id,phone,price,status,code FROM orders WHERE id=? AND user_id=?",
                  oid, g.user["id"])
    return {**dict(o), "balance": profile(g.user["id"])["balance_inr"]}


def owned(oid):
    return store.one("SELECT * FROM orders WHERE id=? AND user_id=?", oid, g.user["id"])


@api.post("/buy")
@authed
def buy():
    data = body()
    country, app = supplier.find(str(data.get("country"))), str(data.get("app"))
    if not country or app not in supplier.APPS:
        return {"error": "Unknown country or app"}, 400
    q = supplier.quote(country)[app]
    wanted, price = data.get("provider_id"), data.get("price")
    live = [o for o in q["offers"] if o["in_stock"] and wanted in (None, o["provider_id"])]
    if not live:
        return {"error": "Sold out. You were not charged."}, 409
    offer = next((o for o in live if o["price_inr"] == price), None)
    if not offer:
        return {"error": "The price changed. Check it and tap again."}, 409
    pid = offer["provider_id"]
    oid = store.place_order(g.user["id"], offer["price_inr"])
    if not oid:
        return {"error": "Insufficient balance"}, 402
    try:
        n = supplier.buy(country["slug"], app, offer["max_cost"], pid)
        ref, phone = n["ref"], n["phone"]
    except Exception:
        store.refund_order(oid, "FAILED", ("CREATING",))
        return {"error": "No number available. You were refunded."}, 502
    if not store.confirm_order(oid, ref, phone, pid):
        supplier.cancel(ref, pid)
        return {"error": "The order timed out and was refunded"}, 502
    return view(oid), 201


@api.get("/status/<oid>")
@authed
def status(oid):
    o = owned(oid)
    if not o:
        return {"error": "Order not found"}, 404
    refresh(o)
    return view(oid)


@api.post("/cancel/<oid>")
@authed
def cancel(oid):
    o = owned(oid)
    if not o:
        return {"error": "Order not found"}, 404
    if not store.set_status(oid, "PENDING", "CANCELLING"):
        return {"error": "This order can no longer be cancelled"}, 409
    try:
        supplier.cancel(o["ref"], o["provider_id"])
    except Exception:
        store.set_status(oid, "CANCELLING", "PENDING")
        return {"error": "Supplier refused the cancel"}, 502
    store.refund_order(oid, "CANCELLED", ("CANCELLING",))
    return view(oid)


def razorpay(method, path, **kw):
    res = requests.request(method, "https://api.razorpay.com/v1" + path,
                           auth=(RZ_ID, RZ_SECRET), timeout=10, **kw)
    res.raise_for_status()
    return res.json()


def signed(key, message, sig):
    want = hmac.new(key.encode(), message, hashlib.sha256).hexdigest()
    return bool(key) and hmac.compare_digest(want.encode(), sig.encode())


def settle(p):
    """Credit a captured payment once, only for the exact amount ordered."""
    t = store.one("SELECT * FROM topups WHERE id=?", str(p.get("order_id")))
    if not t or p.get("status") != "captured" or p.get("currency") != "INR" \
            or p.get("amount") != t["amount"] * 100:
        return False
    store.credit_topup(t["id"])
    return True


@api.post("/wallet/razorpay/order")
@authed
def topup_order():
    amount = body().get("amount")
    if type(amount) is not int or not 10 <= amount <= 50000:
        return {"error": "Enter a whole amount from ₹10 to ₹50,000"}, 400
    if not RZ_ID or not RZ_SECRET:
        return {"error": "Top-ups are not configured"}, 503
    try:
        o = razorpay("POST", "/orders", json={"amount": amount * 100, "currency": "INR",
                                              "payment_capture": 1})
    except requests.RequestException:
        return {"error": "Razorpay is unavailable. Try again."}, 502
    store.add_topup(o["id"], g.user["id"], amount)
    return {"order_id": o["id"], "amount": amount * 100}, 201


@api.post("/wallet/razorpay/verify")
@authed
def topup_verify():
    oid, pid, sig = (str(body().get("razorpay_" + k, "")) for k in ("order_id", "payment_id", "signature"))
    t = store.one("SELECT 1 FROM topups WHERE id=? AND user_id=?", oid, g.user["id"])
    if not t or not signed(RZ_SECRET, f"{oid}|{pid}".encode(), sig):
        return {"error": "Payment could not be verified"}, 400
    try:
        p = razorpay("GET", f"/payments/{pid}")
        credited = p.get("order_id") == oid and settle(p)
    except requests.RequestException:
        credited = False  # the webhook will finish it
    return {"credited": credited, "user": profile(g.user["id"])}, 200 if credited else 202


@api.post("/wallet/razorpay/webhook")
def webhook():
    if not signed(RZ_HOOK, request.get_data(), request.headers.get("X-Razorpay-Signature", "")):
        return {"error": "Bad signature"}, 400
    data = body()
    if data.get("event") in ("payment.captured", "order.paid"):
        settle(data.get("payload", {}).get("payment", {}).get("entity", {}))
    return {"ok": True}


@api.post("/admin/adjust")
def admin_adjust():
    sent = request.headers.get("X-Panel-Key", "")
    if not PANEL_KEY or not hmac.compare_digest(sent.encode(), PANEL_KEY.encode()):
        return {"error": "Operator key required"}, 403
    amount, ref = body().get("amount"), str(body().get("reference", ""))
    if type(amount) is not int or not amount or not ref:
        return {"error": "Send username, a non-zero whole amount and a reference"}, 400
    if not store.adjust(str(body().get("username")), amount, ref):
        return {"error": "Unknown user or insufficient balance"}, 400
    return {"ok": True}


@api.post("/admin/providers/reload")
def admin_reload():
    sent = request.headers.get("X-Panel-Key", "")
    if not PANEL_KEY or not hmac.compare_digest(sent.encode(), PANEL_KEY.encode()):
        return {"error": "Operator key required"}, 403
    try:
        supplier.reload()
    except Exception:
        return {"error": "Invalid provider config. The previous one is still active."}, 400
    return {"providers": supplier.health()}
