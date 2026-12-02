from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from .. import ledger
from ..deps import auth
from ..models import Transaction as T

router = APIRouter(prefix="/clients/{client_ref}", tags=["clients"])

TX_FIELDS = ("id", "type", "category", "amount", "delta", "currency", "occurred_at", "external_id",
             "reverses_id", "flags", "created_by", "created_at")


@router.get("/balance")  # the only client data 'support' may see
def balance(client_ref: str, as_of: str | None = None, known_at: str | None = None, a=Depends(auth("support"))):
    firm, _, conn = a
    try:
        return {"client_ref": client_ref, "as_of": as_of, "known_at": known_at,
                "balances": ledger.balance(conn, firm, client_ref, as_of, known_at)}
    except ledger.Invalid as e:
        raise HTTPException(422, str(e))


@router.get("/summary")
def summary(client_ref: str, a=Depends(auth("read"))):
    firm, _, conn = a
    return {"client_ref": client_ref, "months": ledger.summary(conn, firm, client_ref)}


@router.get("/transactions")
def transactions(client_ref: str, after_id: int = 0, limit: int = Query(100, le=500, ge=1), a=Depends(auth("read"))):
    firm, _, conn = a
    rows = conn.scalars(select(T).where(T.firm_id == firm, T.client_ref == client_ref, T.id > after_id)
                        .order_by(T.id).limit(limit)).all()
    return {"items": [{c: getattr(x, c) for c in TX_FIELDS} for x in rows],
            "next_after_id": rows[-1].id if len(rows) == limit else None}
