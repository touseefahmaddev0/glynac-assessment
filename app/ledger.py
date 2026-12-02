"""Money rules: validation, idempotent ingest, reversals, balances, summaries."""
import re
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

EXPONENT = {"USD": 2, "EUR": 2, "GBP": 2, "CAD": 2, "CHF": 2, "JPY": 0}
TYPES = {"deposit": 1, "withdrawal": -1, "fee": -1}
LARGE_MAJOR = Decimal(100_000)  # ponytail: one flat threshold for all currencies; per-currency/per-firm later
MAX_BATCH = 1000
REF_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
FMT = "%Y-%m-%dT%H:%M:%S"


class Invalid(ValueError):
    pass


def to_minor(amount, currency: str) -> int:
    if isinstance(amount, bool) or amount is None:
        raise Invalid("amount missing or invalid")
    try:
        d = Decimal(str(amount))
    except InvalidOperation:
        raise Invalid("amount not a number")
    if not d.is_finite() or d <= 0:
        raise Invalid("amount must be positive")
    minor = d.scaleb(EXPONENT[currency])
    if minor != minor.to_integral_value():
        raise Invalid(f"too many decimal places for {currency}")
    return int(minor)


def to_major(minor: int, currency: str) -> str:
    return str(Decimal(minor).scaleb(-EXPONENT[currency]).quantize(Decimal(1).scaleb(-EXPONENT[currency])))


def parse_ts(v, end_of_day=False) -> str:
    try:
        if len(str(v)) == 10 and end_of_day:  # date-only as_of => inclusive of that whole day
            return f"{date.fromisoformat(v).isoformat()}T23:59:59"
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise Invalid("occurred_at not ISO-8601")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime(FMT)


def validate(row) -> dict:
    """Raise Invalid with a reason; otherwise return a normalized row."""
    if not isinstance(row, dict):
        raise Invalid("row must be an object")
    for f in ("client_ref", "type", "amount", "currency", "occurred_at"):
        if row.get(f) in (None, ""):
            raise Invalid(f"missing {f}")
    if not isinstance(row["client_ref"], str) or not REF_RE.match(row["client_ref"]):
        raise Invalid("bad client_ref")
    if row["type"] not in TYPES:
        raise Invalid("type must be deposit, withdrawal or fee (use /reverse to correct)")
    if row["currency"] not in EXPONENT:
        raise Invalid("unknown currency")
    ext = row.get("external_id")
    if ext is not None and (not isinstance(ext, str) or not 0 < len(ext) <= 128):
        raise Invalid("bad external_id")
    ts = parse_ts(row["occurred_at"])
    if ts > datetime.now(timezone.utc).strftime(FMT):
        raise Invalid("occurred_at in the future")
    amount = to_minor(row["amount"], row["currency"])
    return dict(client_ref=row["client_ref"], type=row["type"], currency=row["currency"],
                amount=amount, occurred_at=ts, external_id=ext)


def _fp(r) -> tuple:
    return (r["client_ref"], r["type"], r["amount"], r["currency"], r["occurred_at"])


def begin(conn):  # takes the write lock up front: check-then-insert below is race-free
    conn.execute("BEGIN IMMEDIATE")


def audit(conn, firm_id, actor, action, entity_id, detail=""):
    conn.execute("INSERT INTO audit_log(firm_id,actor,action,entity_id,detail) VALUES (?,?,?,?,?)",
                 (firm_id, actor, action, entity_id, detail))


def ingest(conn: sqlite3.Connection, firm_id: int, actor: str, rows: list) -> list[dict]:
    """Per-row outcome: created | duplicate | rejected. One bad row never blocks the rest."""
    out = []
    begin(conn)
    try:
        for i, raw in enumerate(rows):
            try:
                r = validate(raw)
            except Invalid as e:
                out.append({"index": i, "status": "rejected", "reason": str(e)})
                continue
            flags = []
            if r["external_id"]:
                ex = conn.execute("SELECT * FROM transactions WHERE firm_id=? AND external_id=?",
                                  (firm_id, r["external_id"])).fetchone()
                if ex:
                    same = _fp(ex) == _fp(r)
                    out.append({"index": i, "status": "duplicate" if same else "rejected",
                                "id": ex["id"], **({} if same else {"reason": "external_id reused with different content"})})
                    continue
            if conn.execute("SELECT 1 FROM transactions WHERE firm_id=? AND client_ref=? AND type=? AND amount=? "
                            "AND currency=? AND occurred_at=?", (firm_id, *_fp(r))).fetchone():
                flags.append("possible_duplicate")
            if Decimal(r["amount"]).scaleb(-EXPONENT[r["currency"]]) >= LARGE_MAJOR:
                flags.append("large_amount")
            cur = conn.execute(
                "INSERT INTO transactions(firm_id,client_ref,type,category,amount,delta,currency,occurred_at,"
                "external_id,flags,created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (firm_id, r["client_ref"], r["type"], r["type"], r["amount"], TYPES[r["type"]] * r["amount"],
                 r["currency"], r["occurred_at"], r["external_id"], ",".join(flags), actor))
            audit(conn, firm_id, actor, "create", cur.lastrowid, f"{r['type']} {r['amount']} {r['currency']} {','.join(flags)}")
            out.append({"index": i, "status": "created", "id": cur.lastrowid, "flags": flags})
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return out


def reverse(conn, firm_id: int, actor: str, tx_id: int, reason: str = ""):
    """Append an offsetting entry. Returns (new_id, None) or (None, error_code)."""
    begin(conn)
    try:
        t = conn.execute("SELECT * FROM transactions WHERE id=? AND firm_id=?", (tx_id, firm_id)).fetchone()
        if not t:
            conn.execute("ROLLBACK"); return None, "not_found"
        if t["type"] == "reversal":
            conn.execute("ROLLBACK"); return None, "cannot_reverse_a_reversal"
        if conn.execute("SELECT 1 FROM transactions WHERE reverses_id=?", (tx_id,)).fetchone():
            conn.execute("ROLLBACK"); return None, "already_reversed"
        # Effective date = original's, so period balances/summaries are corrected; created_at records when.
        cur = conn.execute(
            "INSERT INTO transactions(firm_id,client_ref,type,category,amount,delta,currency,occurred_at,"
            "reverses_id,created_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (firm_id, t["client_ref"], "reversal", t["category"], t["amount"], -t["delta"], t["currency"],
             t["occurred_at"], tx_id, actor))
        audit(conn, firm_id, actor, "reverse", cur.lastrowid, f"reverses {tx_id}: {reason}")
        conn.execute("COMMIT")
        return cur.lastrowid, None
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def balance(conn, firm_id, client_ref, as_of=None) -> dict:
    sql, args = "SELECT currency, SUM(delta) b FROM transactions WHERE firm_id=? AND client_ref=?", [firm_id, client_ref]
    if as_of:
        sql += " AND occurred_at<=?"; args.append(parse_ts(as_of, end_of_day=True))
    return {r["currency"]: to_major(r["b"], r["currency"]) for r in conn.execute(sql + " GROUP BY currency", args)}


def summary(conn, firm_id, client_ref) -> list[dict]:
    q = """SELECT substr(occurred_at,1,7) month, currency,
      SUM(CASE WHEN category='deposit' THEN delta ELSE 0 END) inflows,
      -SUM(CASE WHEN category='withdrawal' THEN delta ELSE 0 END) outflows,
      -SUM(CASE WHEN category='fee' THEN delta ELSE 0 END) fees, SUM(delta) net
      FROM transactions WHERE firm_id=? AND client_ref=? GROUP BY month, currency ORDER BY month, currency"""
    return [{"month": r["month"], "currency": r["currency"],
             **{k: to_major(r[k], r["currency"]) for k in ("inflows", "outflows", "fees", "net")}}
            for r in conn.execute(q, (firm_id, client_ref))]
