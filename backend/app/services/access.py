"""Company isolation for every HR-side query.

Rules:
* An HR user only ever sees jobs, applications, audit entries and statistics of their own company.
* Within a company, an application is visible to the posting's owner, the job's hiring team and company admins.
  A record HR entered without a job is visible to the person who entered it and to company admins.
* A record outside the caller's scope is reported as not found (404), so its existence is not revealed.
"""
from typing import Optional, Set

from fastapi import HTTPException
from sqlalchemy import and_, false, or_
from sqlalchemy.orm import Query, Session

from app.database.models import Candidate, JobDescription, JobTeamMember

COMPANY_ADMIN = "COMPANY_ADMIN"


def is_admin(user: dict) -> bool:
    return user.get("company_role") == COMPANY_ADMIN


def company_jobs(db: Session, user: dict) -> Query:
    return db.query(JobDescription).filter(JobDescription.company_id == user["company_id"])


def accessible_job_ids(db: Session, user: dict) -> Set[str]:
    """Jobs whose applications this user may see (all company jobs for admins)."""
    jobs = company_jobs(db, user)
    if is_admin(user):
        return {jd.jd_id for jd in jobs.all()}
    owned = {jd.jd_id for jd in jobs.filter(JobDescription.owner_user_id == user["user_id"]).all()}
    team = {row.jd_id for row in db.query(JobTeamMember.jd_id).join(JobDescription, JobDescription.jd_id == JobTeamMember.jd_id)
            .filter(JobTeamMember.user_id == user["user_id"], JobDescription.company_id == user["company_id"]).all()}
    return owned | team


def visible_candidates(db: Session, user: dict) -> Query:
    query = db.query(Candidate).filter(Candidate.company_id == user["company_id"])
    if is_admin(user):
        return query
    job_ids = accessible_job_ids(db, user)
    return query.filter(or_(Candidate.target_jd_id.in_(job_ids) if job_ids else false(),
                            and_(Candidate.target_jd_id.is_(None), Candidate.created_by_user_id == user["user_id"])))


def visible_candidate_ids(db: Session, user: dict) -> Set[str]:
    return {row.candidate_id for row in visible_candidates(db, user).with_entities(Candidate.candidate_id).all()}


def get_candidate(db: Session, user: dict, candidate_id: Optional[str], detail: str = "Candidate not found") -> Candidate:
    cand = visible_candidates(db, user).filter(Candidate.candidate_id == candidate_id).first() if candidate_id else None
    if not cand:
        raise HTTPException(status_code=404, detail=detail)
    return cand


def get_job(db: Session, user: dict, jd_id: Optional[str], detail: str = "Job description not found") -> JobDescription:
    jd = company_jobs(db, user).filter(JobDescription.jd_id == jd_id).first() if jd_id else None
    if not jd:
        raise HTTPException(status_code=404, detail=detail)
    return jd


def can_manage_job(db: Session, user: dict, jd: JobDescription) -> bool:
    if jd.company_id != user["company_id"]:
        return False
    if is_admin(user) or jd.owner_user_id == user["user_id"]:
        return True
    return db.query(JobTeamMember).filter(JobTeamMember.jd_id == jd.jd_id, JobTeamMember.user_id == user["user_id"]).first() is not None


def require_job_manager(db: Session, user: dict, jd: JobDescription) -> JobDescription:
    if not can_manage_job(db, user, jd):
        raise HTTPException(status_code=403, detail="Only the job's owner, its hiring team or a company admin can do this.")
    return jd
