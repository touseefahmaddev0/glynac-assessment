"""Money rules: validation, idempotent ingest, reversals, balances, summaries (SQLAlchemy Core)."""
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import Connection, case, func, insert, select

from .db import write
from .models import audit_log, transactions as t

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


def audit(conn, firm_id, actor, action, entity_id, detail=""):
    conn.execute(insert(audit_log).values(firm_id=firm_id, actor=actor, action=action, entity_id=entity_id, detail=detail))


def ingest(conn: Connection, firm_id: int, actor: str, rows: list) -> list[dict]:
    """Per-row outcome: created | duplicate | rejected. One bad row never blocks the rest."""
    out = []
    with write(conn):
        for i, raw in enumerate(rows):
            try:
                r = validate(raw)
            except Invalid as e:
                out.append({"index": i, "status": "rejected", "reason": str(e)})
                continue
            flags = []
            if r["external_id"]:
                ex = conn.execute(select(t).where(t.c.firm_id == firm_id, t.c.external_id == r["external_id"])).mappings().first()
                if ex:
                    same = _fp(ex) == _fp(r)
                    out.append({"index": i, "status": "duplicate" if same else "rejected",
                                "id": ex["id"], **({} if same else {"reason": "external_id reused with different content"})})
                    continue
            same_content = (t.c.firm_id == firm_id, t.c.client_ref == r["client_ref"], t.c.type == r["type"],
                            t.c.amount == r["amount"], t.c.currency == r["currency"], t.c.occurred_at == r["occurred_at"])
            if conn.execute(select(t.c.id).where(*same_content).limit(1)).first():
                flags.append("possible_duplicate")
            if Decimal(r["amount"]).scaleb(-EXPONENT[r["currency"]]) >= LARGE_MAJOR:
                flags.append("large_amount")
            new_id = conn.execute(insert(t).values(
                firm_id=firm_id, client_ref=r["client_ref"], type=r["type"], category=r["type"], amount=r["amount"],
                delta=TYPES[r["type"]] * r["amount"], currency=r["currency"], occurred_at=r["occurred_at"],
                external_id=r["external_id"], flags=",".join(flags), created_by=actor)).inserted_primary_key[0]
            audit(conn, firm_id, actor, "create", new_id, f"{r['type']} {r['amount']} {r['currency']} {','.join(flags)}")
            out.append({"index": i, "status": "created", "id": new_id, "flags": flags})
    return out


def reverse(conn: Connection, firm_id: int, actor: str, tx_id: int, reason: str = ""):
    """Append an offsetting entry. Returns (new_id, None) or (None, error_code)."""
    with write(conn):
        o = conn.execute(select(t).where(t.c.id == tx_id, t.c.firm_id == firm_id)).mappings().first()
        if not o:
            return None, "not_found"
        if o["type"] == "reversal":
            return None, "cannot_reverse_a_reversal"
        if conn.execute(select(t.c.id).where(t.c.reverses_id == tx_id)).first():
            return None, "already_reversed"
        # Effective date = original's, so period balances/summaries are corrected; created_at records when.
        new_id = conn.execute(insert(t).values(
            firm_id=firm_id, client_ref=o["client_ref"], type="reversal", category=o["category"], amount=o["amount"],
            delta=-o["delta"], currency=o["currency"], occurred_at=o["occurred_at"], reverses_id=tx_id,
            created_by=actor)).inserted_primary_key[0]
        audit(conn, firm_id, actor, "reverse", new_id, f"reverses {tx_id}: {reason}")
        return new_id, None


def balance(conn, firm_id, client_ref, as_of=None) -> dict:
    q = select(t.c.currency, func.sum(t.c.delta).label("b")).where(t.c.firm_id == firm_id, t.c.client_ref == client_ref)
    if as_of:
        q = q.where(t.c.occurred_at <= parse_ts(as_of, end_of_day=True))
    return {r.currency: to_major(r.b, r.currency) for r in conn.execute(q.group_by(t.c.currency))}


def summary(conn, firm_id, client_ref) -> list[dict]:
    month = func.substr(t.c.occurred_at, 1, 7).label("month")
    by = lambda cat: func.sum(case((t.c.category == cat, t.c.delta), else_=0))
    q = (select(month, t.c.currency, by("deposit").label("inflows"), (-by("withdrawal")).label("outflows"),
                (-by("fee")).label("fees"), func.sum(t.c.delta).label("net"))
         .where(t.c.firm_id == firm_id, t.c.client_ref == client_ref)
         .group_by(month, t.c.currency).order_by(month, t.c.currency))
    return [{"month": r.month, "currency": r.currency,
             **{k: to_major(getattr(r, k), r.currency) for k in ("inflows", "outflows", "fees", "net")}}
            for r in conn.execute(q)]
