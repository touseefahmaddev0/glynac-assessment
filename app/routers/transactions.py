from fastapi import APIRouter, Body, Depends, HTTPException

from .. import ledger
from ..deps import auth

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.post("/bulk")
def bulk(rows: list = Body(...), a=Depends(auth("write"))):
    firm, actor, conn = a
    if len(rows) > ledger.MAX_BATCH:
        raise HTTPException(413, f"max {ledger.MAX_BATCH} rows per request")
    res = ledger.ingest(conn, firm, actor, rows)
    count = lambda s: sum(r["status"] == s for r in res)
    return {"created": count("created"), "duplicate": count("duplicate"), "rejected": count("rejected"), "results": res}


@router.post("/{tx_id}/reverse", status_code=201)
def reverse(tx_id: int, body: dict = Body(default={}), a=Depends(auth("write"))):
    firm, actor, conn = a
    new_id, err = ledger.reverse(conn, firm, actor, tx_id, str(body.get("reason", ""))[:500])
    if err:
        raise HTTPException(404 if err == "not_found" else 409, err)
    return {"id": new_id, "reverses": tx_id}
