from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from ..deps import auth
from ..models import AuditLog

router = APIRouter(prefix="/audit", tags=["audit"])

AUDIT_FIELDS = ("id", "firm_id", "actor", "action", "entity_id", "detail", "at")


@router.get("")
def get_audit(after_id: int = 0, limit: int = Query(100, le=500, ge=1), a=Depends(auth("read"))):
    firm, _, conn = a
    rows = conn.scalars(select(AuditLog).where(AuditLog.firm_id == firm, AuditLog.id > after_id)
                        .order_by(AuditLog.id).limit(limit))
    return {"items": [{c: getattr(x, c) for c in AUDIT_FIELDS} for x in rows]}
