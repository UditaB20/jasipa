from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.auth.security import require_hr
from app.database.models import AuditLog
from app.database.session import get_db
from app.mcp.tools import ATSTools
from app.schemas.audit import AuditLogResponse
from app.services.access import get_candidate, is_admin, visible_candidate_ids
from app.services.audit_service import verify_chain
from sqlalchemy import false, or_

router = APIRouter(prefix="/audit", tags=["Auditability & Candidate Memory"])


@router.get("/candidate/{candidate_id}")
def get_candidate_audit_trail(candidate_id: str, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Chronological record of every agent output and human action for one candidate."""
    get_candidate(db, current_user, candidate_id)
    history = ATSTools.get_candidate_history(db, candidate_id)
    if "error" in history:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return history


@router.get("/logs", response_model=List[AuditLogResponse])
def get_audit_logs(limit: int = Query(100, ge=1, le=1000), candidate_id: Optional[str] = None,
                   current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    query = db.query(AuditLog).filter(AuditLog.company_id == current_user["company_id"])
    if candidate_id:
        get_candidate(db, current_user, candidate_id)
        query = query.filter(AuditLog.candidate_id == candidate_id)
    elif not is_admin(current_user):
        # Company-level events (jobs, rubrics, members) plus applications this user can see.
        ids = visible_candidate_ids(db, current_user)
        query = query.filter(or_(AuditLog.candidate_id.is_(None), AuditLog.candidate_id.in_(ids) if ids else false()))
    return query.order_by(AuditLog.seq.desc().nullslast(), AuditLog.timestamp.desc()).limit(limit).all()


@router.get("/verify")
def verify_audit_integrity(current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Recomputes every entry hash and checks the chain links; any edited or deleted entry is reported."""
    return verify_chain(db, company_id=current_user["company_id"])
