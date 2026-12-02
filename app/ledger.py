"""Money rules: validation, idempotent ingest, reversals, balances, summaries (SQLAlchemy Core)."""
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import case, func, insert, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import AuditLog, Transaction as T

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


def ingest(s: Session, firm_id: int, actor: str, rows: list) -> list[dict]:
    """Per-row outcome: created | duplicate | rejected. One bad row never blocks the rest.

    Constant number of queries per batch (prefetch + bulk insert), not per row. If a concurrent request
    commits a conflicting external_id between our prefetch and insert, the unique index rejects our batch
    and we retry it, so the prefetch sees the winner.
    """
    attempt = 0
    while True:
        try:
            out = _ingest(s, firm_id, actor, rows)
            s.commit()
            return out
        except IntegrityError:
            s.rollback()
            attempt += 1
            if attempt == 3:
                raise


def _ingest(s, firm_id, actor, rows):
    out: list[dict] = [{} for _ in rows]
    valid: list[tuple[int, dict]] = []
    for i, raw in enumerate(rows):
        try:
            valid.append((i, validate(raw)))
        except Invalid as e:
            out[i] = {"index": i, "status": "rejected", "reason": str(e)}

    # One query each: existing external_ids, and existing identical-looking transactions.
    ext_ids = {r["external_id"] for _, r in valid if r["external_id"]}
    known = {}  # external_id -> (fingerprint, existing id | ("new", position in `new`))
    if ext_ids:
        for x in s.scalars(select(T).where(T.firm_id == firm_id, T.external_id.in_(ext_ids))):
            known[x.external_id] = ((x.client_ref, x.type, x.amount, x.currency, x.occurred_at), x.id)
    fps = {_fp(r) for _, r in valid}
    seen = set()
    if fps:
        seen = set(map(tuple, s.execute(select(T.client_ref, T.type, T.amount, T.currency, T.occurred_at).where(
            T.firm_id == firm_id, tuple_(T.client_ref, T.type, T.amount, T.currency, T.occurred_at).in_(fps)))))

    new = []  # row dicts to insert, in order
    for i, r in valid:
        fp, ext = _fp(r), r["external_id"]
        if ext in known:
            same = known[ext][0] == fp
            out[i] = {"index": i, "status": "duplicate" if same else "rejected", "_ref": known[ext][1],
                      **({} if same else {"reason": "external_id reused with different content"})}
            continue
        flags = (["possible_duplicate"] if fp in seen else []) + (
            ["large_amount"] if Decimal(r["amount"]).scaleb(-EXPONENT[r["currency"]]) >= LARGE_MAJOR else [])
        seen.add(fp)
        if ext:
            known[ext] = (fp, ("new", len(new)))
        out[i] = {"index": i, "status": "created", "_ref": ("new", len(new)), "flags": flags}
        new.append(dict(firm_id=firm_id, client_ref=r["client_ref"], type=r["type"], category=r["type"],
                        amount=r["amount"], delta=TYPES[r["type"]] * r["amount"], currency=r["currency"],
                        occurred_at=r["occurred_at"], external_id=ext, flags=",".join(flags), created_by=actor))

    ids: list[int] = []
    if new:
        # One multi-row INSERT..RETURNING (not one per row). SQLite allocates rowids in VALUES order while we hold
        # the write lock, so the returned id set sorted ascending lines up with `new`.
        ids = sorted(s.scalars(insert(T).returning(T.id), new))
        s.execute(insert(AuditLog), [dict(firm_id=firm_id, actor=actor, action="create", entity_id=i,
                                          detail=f"{n['type']} {n['amount']} {n['currency']} {n['flags']}")
                                     for i, n in zip(ids, new)])
    for e in out:
        if "_ref" in e:
            ref = e.pop("_ref")
            e["id"] = ids[ref[1]] if isinstance(ref, tuple) else ref
    return out


def reverse(s: Session, firm_id: int, actor: str, tx_id: int, reason: str = ""):
    """Append an offsetting entry. Returns (new_id, None) or (None, error_code)."""
    o = s.scalar(select(T).where(T.id == tx_id, T.firm_id == firm_id))
    if not o:
        return None, "not_found"
    if o.type == "reversal":
        return None, "cannot_reverse_a_reversal"
    # Effective date = original's, so period balances/summaries are corrected; created_at records when.
    rev = T(firm_id=firm_id, client_ref=o.client_ref, type="reversal", category=o.category, amount=o.amount,
            delta=-o.delta, currency=o.currency, occurred_at=o.occurred_at, reverses_id=tx_id, created_by=actor)
    s.add(rev)
    try:
        s.flush()
    except IntegrityError:  # unique(reverses_id): already reversed (also covers a concurrent reversal)
        s.rollback()
        return None, "already_reversed"
    s.add(AuditLog(firm_id=firm_id, actor=actor, action="reverse", entity_id=rev.id, detail=f"reverses {tx_id}: {reason}"))
    s.commit()
    return rev.id, None


def balance(s: Session, firm_id, client_ref, as_of=None, known_at=None) -> dict:
    """as_of: effective date of entries. known_at: only entries recorded by then (ledger as it was known)."""
    q = select(T.currency, func.sum(T.delta).label("b")).where(T.firm_id == firm_id, T.client_ref == client_ref)
    if as_of:
        q = q.where(T.occurred_at <= parse_ts(as_of, end_of_day=True))
    if known_at:  # created_at carries milliseconds; include the whole named second
        q = q.where(T.created_at <= parse_ts(known_at, end_of_day=True) + ".999")
    return {r.currency: to_major(r.b, r.currency) for r in s.execute(q.group_by(T.currency))}


def summary(s: Session, firm_id, client_ref) -> list[dict]:
    month = func.substr(T.occurred_at, 1, 7).label("month")
    by = lambda cat: func.sum(case((T.category == cat, T.delta), else_=0))
    q = (select(month, T.currency, by("deposit").label("inflows"), (-by("withdrawal")).label("outflows"),
                (-by("fee")).label("fees"), func.sum(T.delta).label("net"))
         .where(T.firm_id == firm_id, T.client_ref == client_ref)
         .group_by(month, T.currency).order_by(month, T.currency))
    return [{"month": r.month, "currency": r.currency,
             **{k: to_major(getattr(r, k), r.currency) for k in ("inflows", "outflows", "fees", "net")}}
            for r in s.execute(q)]
