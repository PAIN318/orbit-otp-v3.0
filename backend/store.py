import hashlib, hmac, logging, os, secrets, sqlite3, threading, time, uuid
from contextlib import contextmanager

PATH = os.getenv("DB_PATH", "panel.db")
SESSION_TTL = 7 * 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
 password_hash TEXT NOT NULL, balance_inr INTEGER NOT NULL DEFAULT 0 CHECK(balance_inr>=0), created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS transactions(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 type TEXT NOT NULL, amount INTEGER NOT NULL, balance_after INTEGER NOT NULL, reference TEXT, created REAL NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS tx_ref ON transactions(type, reference) WHERE reference IS NOT NULL;
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 ref TEXT, phone TEXT, price INTEGER NOT NULL, status TEXT NOT NULL, code TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS topups(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 amount INTEGER NOT NULL, created REAL NOT NULL)
"""

_INIT_LOCK = threading.Lock()
_DB_READY = False


def _ensure_parent_dir():
    parent = os.path.dirname(os.path.abspath(PATH))
    if parent:
        os.makedirs(parent, exist_ok=True)


def connect():
    _ensure_parent_dir()
    con = sqlite3.connect(PATH, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def tx():
    ensure_init()
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.execute("COMMIT")
    finally:
        con.close()  # closing rolls back anything uncommitted


def rows(sql, *args):
    ensure_init()
    con = connect()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def one(sql, *args):
    return next(iter(rows(sql, *args)), None)


def init():
    global _DB_READY
    for attempt in range(20):  # several Gunicorn workers may start at once
        try:
            con = connect()
            try:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("BEGIN IMMEDIATE")
                cols = [r["name"] for r in con.execute("PRAGMA table_info(orders)")]
                if cols and "user_id" not in cols:  # old shared-wallet schema
                    con.execute("ALTER TABLE orders RENAME TO orders_legacy")
                for stmt in SCHEMA.split(";"):
                    stmt = stmt.strip()
                    if stmt:
                        con.execute(stmt)
                con.execute("COMMIT")
                _DB_READY = True
                return
            finally:
                con.close()
        except sqlite3.OperationalError:
            if attempt == 19:
                raise
            time.sleep(0.25)


def ensure_init():
    if _DB_READY:
        return
    with _INIT_LOCK:
        if not _DB_READY:
            init()


def _secret():
    if os.getenv("SECRET_KEY"):
        return os.environ["SECRET_KEY"].encode()
    if os.getenv("FLASK_ENV") == "production":
        logging.warning("SECRET_KEY is not set; using the database fallback")
    with tx() as c:
        c.execute("INSERT OR IGNORE INTO meta VALUES('secret',?)", (secrets.token_hex(32),))
        return c.execute("SELECT value FROM meta WHERE key='secret'").fetchone()[0].encode()


init()
SECRET = _secret()


def _hash(token):
    return hmac.new(SECRET, token.encode(), hashlib.sha256).hexdigest()


def create_user(name, password_hash):
    try:
        with tx() as c:
            return c.execute("INSERT INTO users(username,password_hash,created) VALUES(?,?,?)",
                             (name, password_hash, time.time())).lastrowid
    except sqlite3.IntegrityError:
        return None


def new_session(uid):
    token = secrets.token_urlsafe(32)
    with tx() as c:
        c.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        c.execute("INSERT INTO sessions VALUES(?,?,?)", (_hash(token), uid, time.time() + SESSION_TTL))
    return token


def session_user(token):
    return one("SELECT u.id,u.username,u.balance_inr FROM sessions s JOIN users u ON u.id=s.user_id"
               " WHERE s.token_hash=? AND s.expires>?", _hash(token), time.time())


def revoke(token):
    with tx() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=?", (_hash(token),))


def _move(c, uid, kind, amount, ref):
    """Conditional balance change plus its ledger row. Caller holds tx()."""
    cur = c.execute("UPDATE users SET balance_inr=balance_inr+? WHERE id=? AND balance_inr+?>=0",
                    (amount, uid, amount))
    if cur.rowcount != 1:
        return False
    c.execute("INSERT INTO transactions(user_id,type,amount,balance_after,reference,created)"
              " SELECT id,?,?,balance_inr,?,? FROM users WHERE id=?", (kind, amount, ref, time.time(), uid))
    return True


def _seen(c, kind, ref):
    return c.execute("SELECT 1 FROM transactions WHERE type=? AND reference=?", (kind, ref)).fetchone()


def place_order(uid, price):
    oid = uuid.uuid4().hex
    with tx() as c:
        if not _move(c, uid, "debit", -price, oid):
            return None
        c.execute("INSERT INTO orders(id,user_id,price,status,created) VALUES(?,?,?,'CREATING',?)",
                  (oid, uid, price, time.time()))
    return oid


def confirm_order(oid, ref, phone):
    with tx() as c:
        return c.execute("UPDATE orders SET status='PENDING',ref=?,phone=?,created=? WHERE id=?"
                         " AND status='CREATING'", (ref, phone, time.time(), oid)).rowcount == 1


def set_status(oid, old, new, code=None):
    with tx() as c:
        return c.execute("UPDATE orders SET status=?,code=COALESCE(?,code) WHERE id=? AND status=?",
                         (new, code, oid, old)).rowcount == 1


def refund_order(oid, status, allowed):
    with tx() as c:
        o = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not o or o["status"] not in allowed or _seen(c, "refund", oid):
            return False
        c.execute("UPDATE orders SET status=? WHERE id=?", (status, oid))
        return _move(c, o["user_id"], "refund", o["price"], oid)


def add_topup(rz_id, uid, amount):
    with tx() as c:
        c.execute("INSERT INTO topups VALUES(?,?,?,?)", (rz_id, uid, amount, time.time()))


def credit_topup(rz_id):
    with tx() as c:
        t = c.execute("SELECT * FROM topups WHERE id=?", (rz_id,)).fetchone()
        if t and not _seen(c, "topup", rz_id):
            _move(c, t["user_id"], "topup", t["amount"], rz_id)


def adjust(username, amount, ref):
    with tx() as c:
        u = c.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        if not u:
            return False
        return bool(_seen(c, "adjust", ref)) or _move(c, u["id"], "adjust", amount, ref)
