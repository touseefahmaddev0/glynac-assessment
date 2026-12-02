from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import db
from .models import ApiKey

RANK = {"support": 0, "read": 1, "write": 2}


def get_conn():
    with Session(db.engine(), expire_on_commit=False) as s:
        yield s


def auth(min_role: str):
    """Resolve X-API-Key -> (firm_id, actor, session). Firm always comes from the key, never from the request."""
    def dep(x_api_key: str = Header(default=""), conn: Session = Depends(get_conn)):
        k = conn.scalar(select(ApiKey).where(ApiKey.key_hash == db.hash_key(x_api_key)))
        if not k:
            raise HTTPException(401, "invalid api key")
        if RANK[k.role] < RANK[min_role]:
            raise HTTPException(403, f"requires {min_role} access")
        return k.firm_id, f"{k.label}#{k.role}", conn
    return dep
