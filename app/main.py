from contextlib import asynccontextmanager

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query

from . import db, ledger

RANK = {"support": 0, "read": 1, "write": 2}


@asynccontextmanager
async def lifespan(_):
    db.init()
    yield


app = FastAPI(title="Tenant Ledger", lifespan=lifespan)


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def auth(min_role: str):
    """Resolve X-API-Key -> (firm_id, actor). Firm always comes from the key, never from the request."""
    def dep(x_api_key: str = Header(default=""), conn=Depends(get_conn)):
        k = conn.execute("SELECT firm_id, role, label FROM api_keys WHERE key_hash=?",
                         (db.hash_key(x_api_key),)).fetchone()
        if not k:
            raise HTTPException(401, "invalid api key")
        if RANK[k["role"]] < RANK[min_role]:
            raise HTTPException(403, f"requires {min_role} access")
        return k["firm_id"], f"{k['label']}#{k['role']}", conn
    return dep


@app.post("/transactions/bulk")
def bulk(rows: list = Body(...), a=Depends(auth("write"))):
    firm, actor, conn = a
    if len(rows) > ledger.MAX_BATCH:
        raise HTTPException(413, f"max {ledger.MAX_BATCH} rows per request")
    res = ledger.ingest(conn, firm, actor, rows)
    count = lambda s: sum(r["status"] == s for r in res)
    return {"created": count("created"), "duplicate": count("duplicate"), "rejected": count("rejected"), "results": res}


@app.post("/transactions/{tx_id}/reverse", status_code=201)
def reverse(tx_id: int, body: dict = Body(default={}), a=Depends(auth("write"))):
    firm, actor, conn = a
    new_id, err = ledger.reverse(conn, firm, actor, tx_id, str(body.get("reason", ""))[:500])
    if err:
        raise HTTPException(404 if err == "not_found" else 409, err)
    return {"id": new_id, "reverses": tx_id}


@app.get("/clients/{client_ref}/balance")  # the only client data 'support' may see
def balance(client_ref: str, as_of: str | None = None, a=Depends(auth("support"))):
    firm, _, conn = a
    try:
        return {"client_ref": client_ref, "as_of": as_of, "balances": ledger.balance(conn, firm, client_ref, as_of)}
    except ledger.Invalid as e:
        raise HTTPException(422, str(e))


@app.get("/clients/{client_ref}/summary")
def summary(client_ref: str, a=Depends(auth("read"))):
    firm, _, conn = a
    return {"client_ref": client_ref, "months": ledger.summary(conn, firm, client_ref)}


@app.get("/clients/{client_ref}/transactions")
def transactions(client_ref: str, after_id: int = 0, limit: int = Query(100, le=500, ge=1), a=Depends(auth("read"))):
    firm, _, conn = a
    rows = conn.execute("SELECT id,type,category,amount,delta,currency,occurred_at,external_id,reverses_id,flags,created_by,created_at "
                        "FROM transactions WHERE firm_id=? AND client_ref=? AND id>? ORDER BY id LIMIT ?",
                        (firm, client_ref, after_id, limit)).fetchall()
    return {"items": [dict(r) for r in rows], "next_after_id": rows[-1]["id"] if len(rows) == limit else None}


@app.get("/audit")
def audit_log(after_id: int = 0, limit: int = Query(100, le=500, ge=1), a=Depends(auth("read"))):
    firm, _, conn = a
    rows = conn.execute("SELECT * FROM audit_log WHERE firm_id=? AND id>? ORDER BY id LIMIT ?", (firm, after_id, limit))
    return {"items": [dict(r) for r in rows]}
