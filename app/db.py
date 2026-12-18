"""Read-only access to the claims database. The assistant never writes to it."""
import datetime as dt
import sqlite3

from config import DB_PATH


def _db_file():
    """The kit's database file, or any .db in the same folder if a changed DATA_DIR names it differently."""
    if DB_PATH.exists():
        return DB_PATH
    return next(iter(sorted(DB_PATH.parent.glob("*.db"))), None)


_FILE = _db_file()
DB_SOURCE = f"database: {(_FILE or DB_PATH).name}"


def connect():
    if _FILE:
        con = sqlite3.connect(f"file:{_FILE}?mode=ro", uri=True, check_same_thread=False)
    else:
        # no .db file: load the SQL dump into memory; the files on disk are still only read
        con = sqlite3.connect(":memory:", check_same_thread=False)
        dump = next(iter(sorted(DB_PATH.parent.glob("*.sql"))), None)
        if dump:
            con.executescript(dump.read_text())
    con.execute("PRAGMA query_only = ON")
    con.row_factory = sqlite3.Row
    return con


_con = None


def con():
    global _con
    if _con is None:
        _con = connect()
    return _con


def q(sql, args=()):
    return [dict(r) for r in con().execute(sql, args).fetchall()]


def one(sql, args=()):
    r = q(sql, args)
    return r[0] if r else None


def _d(s):
    try:
        return dt.date.fromisoformat(s[:10]) if s else None
    except Exception:
        return None


def claim(claim_no):
    c = one("SELECT * FROM claims WHERE claim_no = ?", (claim_no,))
    if not c:
        return None
    c["policy"] = one("SELECT * FROM policies WHERE policy_no = ?", (c["policy_no"],)) or {}
    c["customer"] = one("SELECT * FROM customers WHERE customer_id = ?", (c["policy"].get("customer_id"),)) or {}
    c["items"] = q("SELECT * FROM claim_items WHERE claim_no = ? ORDER BY item_id", (claim_no,))
    c["surveys"] = q("SELECT * FROM surveys WHERE claim_no = ? ORDER BY survey_date", (claim_no,))
    c["payments"] = q("SELECT * FROM payments WHERE claim_no = ? ORDER BY paid_on", (claim_no,))
    c["garage"] = one("SELECT * FROM garages WHERE garage_id = ?", (c["garage_id"],)) or {}
    c["approver"] = one("SELECT * FROM staff WHERE staff_id = ?", (c["approver_id"],)) if c.get("approver_id") else None
    for k in ("loss_date", "intimation_date", "last_updated"):
        c[k] = _d(c.get(k))
    p = c["policy"]
    for k in ("start_date", "end_date", "registration_date"):
        p[k] = _d(p.get(k))
    p["addon_list"] = [a.strip().upper() for a in (p.get("addons") or "").split(",") if a.strip()]
    return c


def policy(policy_no):
    p = one("SELECT * FROM policies WHERE policy_no = ?", (policy_no,))
    if p:
        for k in ("start_date", "end_date", "registration_date"):
            p[k] = _d(p.get(k))
        p["addon_list"] = [a.strip().upper() for a in (p.get("addons") or "").split(",") if a.strip()]
    return p


def claims_on_policy(policy_no):
    rows = q("SELECT * FROM claims WHERE policy_no = ? ORDER BY intimation_date, claim_no", (policy_no,))
    for r in rows:
        r["loss_date"], r["intimation_date"] = _d(r["loss_date"]), _d(r["intimation_date"])
    return rows


def customer_claims(customer_id):
    return q("""SELECT c.claim_no, c.status, c.loss_date, c.policy_no, p.make, p.model, p.registration_no
                FROM claims c JOIN policies p USING(policy_no) WHERE p.customer_id = ?
                ORDER BY c.loss_date""", (customer_id,))


def customer_policies(customer_id):
    return q("SELECT policy_no FROM policies WHERE customer_id = ?", (customer_id,))


def customer(customer_id):
    return one("SELECT * FROM customers WHERE customer_id = ?", (customer_id,))


def staff(staff_id):
    return one("SELECT * FROM staff WHERE staff_id = ?", (staff_id,))


def garage(gid):
    return one("SELECT * FROM garages WHERE garage_id = ?", (gid,))


def schema_text():
    rows = q("SELECT name, sql FROM sqlite_master WHERE type='table'")
    return "\n".join(r["sql"] for r in rows if r["sql"])


def distinct(table, col, limit=40):
    return [r[col] for r in q(f"SELECT DISTINCT {col} FROM {table} LIMIT {int(limit)}")]
