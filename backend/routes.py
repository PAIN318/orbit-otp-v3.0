def view(oid):
    o = store.one("SELECT id,phone,price,status,code FROM orders WHERE id=? AND user_id=?",
                  oid, g.user["id"])
    if not o:
        return {"error": "Order not found"}, 404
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
    if not q["in_stock"]:
        return {"error": "Sold out. You were not charged."}, 409
    if data.get("price") != q["price"]:
        return {"error": "The price changed. Check it and tap again."}, 409
    oid = store.place_order(g.user["id"], q["price"])
    if not oid:
        return {"error": "Insufficient balance"}, 402
    try:
        max_cost = q.get("cost")
        n = supplier.buy(country["slug"], app, max_cost)
        ref, phone = n["ref"], n["phone"]
    except Exception:
        store.refund_order(oid, "FAILED", ("CREATING",))
        return {"error": "No number available. You were refunded."}, 502
    if not store.confirm_order(oid, ref, phone):
        try:
            supplier.cancel(ref)
        except Exception:
            pass
        return {"error": "The order timed out and was refunded"}, 502
    res = view(oid)
    return (res, 201) if isinstance(res, dict) else res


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
        supplier.cancel(o["ref"])
    except Exception:
        store.set_status(oid, "CANCELLING", "PENDING")
        return {"error": "Supplier refused the cancel"}, 502
    store.refund_order(oid, "CANCELLED", ("CANCELLING",))
    return view(oid)
