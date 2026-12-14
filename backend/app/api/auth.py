import re
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.database.models import Candidate, CandidateProfile, Company, User
from app.auth.security import verify_password, hash_password, create_access_token, get_current_user
from app.services.tenancy import COMPANY_ADMIN, create_company, create_user
from app.services.audit_service import log_event

router = APIRouter(prefix="/auth", tags=["Authentication"])

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
INVALID_CREDENTIALS = "Incorrect email or password."


def normalize_email(value: str) -> str:
    value = (value or "").strip().lower()
    if not EMAIL_PATTERN.match(value) or len(value) > 254:
        raise ValueError("Enter a valid email address.")
    return value


class LoginRequest(BaseModel):
    email: str
    password: str


class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value):
        return normalize_email(value)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Name is required.")
        return value


class CompanyRegisterRequest(RegisterRequest):
    company_name: str = Field(min_length=2, max_length=120)
    industry: str | None = Field(None, max_length=80)
    website: str | None = Field(None, max_length=200)

    @field_validator("company_name")
    @classmethod
    def clean_company(cls, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Company name is required.")
        return value


def email_taken(db: Session, email: str) -> bool:
    return (db.query(User).filter(User.email == email).first() is not None
            or db.query(CandidateProfile).filter(CandidateProfile.email == email).first() is not None)


def hr_session(db: Session, user: User) -> dict:
    company = db.query(Company).filter(Company.company_id == user.company_id).first()
    token = create_access_token(data={"sub": user.email, "uid": user.user_id, "role": "HR", "name": user.name,
                                      "company_id": user.company_id})
    info = {"email": user.email, "name": user.name, "role": "HR", "user_id": user.user_id,
            "company_id": user.company_id, "company_name": company.name if company else None,
            "company_role": user.role, "is_platform_admin": bool(user.is_platform_admin)}
    return {"access_token": token, "token_type": "bearer", "role": "HR", "user": info}


def candidate_session(db: Session, profile: CandidateProfile) -> dict:
    # candidate_id is the person's most recent application (or their registration placeholder) for older clients.
    latest = (db.query(Candidate).filter(Candidate.profile_id == profile.profile_id)
              .order_by(Candidate.target_jd_id.is_(None).asc(), Candidate.updated_at.desc()).first())
    candidate_id = latest.candidate_id if latest else None
    token = create_access_token(data={"sub": profile.email, "uid": profile.profile_id, "role": "CANDIDATE", "name": profile.name,
                                      "profile_id": profile.profile_id, "candidate_id": candidate_id})
    return {"access_token": token, "token_type": "bearer", "role": "CANDIDATE",
            "user": {"email": profile.email, "name": profile.name, "role": "CANDIDATE", "profile_id": profile.profile_id,
                     "candidate_id": candidate_id}}


@router.post("/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    email = req.email.strip().lower()

    user = db.query(User).filter(User.email == email).first()
    if user:
        if not user.is_active or not verify_password(req.password, user.password_hash):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=INVALID_CREDENTIALS)
        return hr_session(db, user)

    profile = db.query(CandidateProfile).filter(CandidateProfile.email == email).first()
    # Candidates created by HR (or imported) have no portal profile and cannot sign in.
    if not profile or not verify_password(req.password, profile.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=INVALID_CREDENTIALS)
    return candidate_session(db, profile)


def create_candidate_account(db: Session, name: str, email: str, password: str) -> CandidateProfile:
    profile = CandidateProfile(name=name, email=email, password_hash=hash_password(password), skills_extracted=[], resume_profile={})
    db.add(profile)
    db.flush()
    # Placeholder application row: becomes the first application, so the id in the session stays stable.
    db.add(Candidate(name=name, email=email, profile_id=profile.profile_id, current_stage="REGISTERED",
                     skills_extracted=[], resume_profile={}, source="candidate_portal"))
    db.commit()
    db.refresh(profile)
    return profile


@router.post("/register", status_code=201)
def register_candidate(req: RegisterRequest, db: Session = Depends(get_db)):
    """Creates a candidate portal account. Existing records are never claimed by email alone."""
    if email_taken(db, req.email):
        raise HTTPException(status_code=409, detail="An account with this email already exists. Sign in instead.")
    profile = create_candidate_account(db, req.name, req.email, req.password)
    session = candidate_session(db, profile)
    log_event(db, stage="REGISTERED", event="Candidate portal account created", agent="CandidatePortal",
              candidate_id=session["user"]["candidate_id"], model_name="n/a")
    return session


@router.post("/register-company", status_code=201)
def register_company(req: CompanyRegisterRequest, db: Session = Depends(get_db)):
    """Creates a new, empty company workspace and signs its first admin in."""
    if email_taken(db, req.email):
        raise HTTPException(status_code=409, detail="An account with this email already exists. Sign in instead.")
    company = create_company(db, req.company_name, industry=req.industry, website=req.website)
    user = create_user(db, company, req.email, req.name, COMPANY_ADMIN, req.password)
    db.commit()
    log_event(db, stage="COMPANY_CREATED", event=f"Company workspace created: {company.name}", agent=f"HR ({user.name})",
              company_id=company.company_id, input_reference={"company_id": company.company_id, "admin_user_id": user.user_id},
              model_name="n/a")
    return hr_session(db, user)


@router.get("/me")
def get_current_user_profile(user: dict = Depends(get_current_user)):
    return user
