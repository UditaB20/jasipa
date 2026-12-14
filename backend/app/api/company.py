"""Company workspace: profile and members. Admins manage members; everyone in the company can list them."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.auth import email_taken, normalize_email
from app.auth.security import require_company_admin, require_hr
from app.database.models import Company, JobDescription, User
from app.database.session import get_db
from app.services.audit_service import log_event
from app.services.tenancy import COMPANY_ADMIN, create_user

router = APIRouter(prefix="/company", tags=["Company Workspace"])
Role = Literal["COMPANY_ADMIN", "RECRUITER", "REVIEWER"]


class MemberCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str
    role: Role = "RECRUITER"
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        return normalize_email(value)


class MemberUpdate(BaseModel):
    role: Optional[Role] = None
    is_active: Optional[bool] = None


class CompanyUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=120)
    industry: Optional[str] = Field(None, max_length=80)
    website: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = Field(None, max_length=4000)


def member_dict(user: User, owned_jobs: int = 0) -> dict:
    return {"user_id": user.user_id, "name": user.name, "email": user.email, "role": user.role,
            "is_active": user.is_active is not False, "owned_jobs": owned_jobs,
            "created_at": user.created_at.isoformat() if user.created_at else None}


def company_dict(db: Session, company: Company) -> dict:
    users = db.query(User).filter(User.company_id == company.company_id).order_by(User.created_at.asc()).all()
    owned = {}
    for (owner,) in db.query(JobDescription.owner_user_id).filter(JobDescription.company_id == company.company_id).all():
        owned[owner] = owned.get(owner, 0) + 1
    return {"company_id": company.company_id, "name": company.name, "slug": company.slug, "industry": company.industry,
            "website": company.website, "description": company.description,
            "members": [member_dict(u, owned.get(u.user_id, 0)) for u in users]}


def _company(db: Session, user: dict) -> Company:
    return db.query(Company).filter(Company.company_id == user["company_id"]).first()


@router.get("/")
def get_company(user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    return company_dict(db, _company(db, user))


@router.patch("/")
def update_company(payload: CompanyUpdate, user: dict = Depends(require_company_admin), db: Session = Depends(get_db)):
    company = _company(db, user)
    changes = payload.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(company, key, value.strip() if isinstance(value, str) else value)
    db.commit()
    log_event(db, stage="COMPANY_UPDATED", event="Company profile updated", agent=f"HR ({user['name']})",
              company_id=company.company_id, input_reference={"fields": sorted(changes)}, model_name="n/a")
    return company_dict(db, company)


@router.post("/members", status_code=201)
def add_member(payload: MemberCreate, user: dict = Depends(require_company_admin), db: Session = Depends(get_db)):
    if email_taken(db, payload.email):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    member = create_user(db, _company(db, user), payload.email, " ".join(payload.name.split()), payload.role, payload.password)
    db.commit()
    log_event(db, stage="COMPANY_MEMBER_ADDED", event=f"Member added: {member.name} ({member.role})", agent=f"HR ({user['name']})",
              company_id=user["company_id"], input_reference={"user_id": member.user_id, "role": member.role}, model_name="n/a")
    return member_dict(member)


@router.patch("/members/{user_id}")
def update_member(user_id: str, payload: MemberUpdate, user: dict = Depends(require_company_admin), db: Session = Depends(get_db)):
    member = db.query(User).filter(User.user_id == user_id, User.company_id == user["company_id"]).first()
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    changes = payload.model_dump(exclude_unset=True)
    demoting = changes.get("role", member.role) != COMPANY_ADMIN or changes.get("is_active") is False
    if member.role == COMPANY_ADMIN and demoting:
        admins = db.query(User).filter(User.company_id == user["company_id"], User.role == COMPANY_ADMIN,
                                       User.is_active.isnot(False)).count()
        if admins <= 1:
            raise HTTPException(status_code=409, detail="A company needs at least one active admin.")
    for key, value in changes.items():
        setattr(member, key, value)
    db.commit()
    log_event(db, stage="COMPANY_MEMBER_UPDATED", event=f"Member updated: {member.name}", agent=f"HR ({user['name']})",
              company_id=user["company_id"], input_reference={"user_id": member.user_id, **changes}, model_name="n/a")
    return member_dict(member)
