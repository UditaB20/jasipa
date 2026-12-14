"""Company workspaces: bootstrap, legacy-data backfill and the demo companies.

Installs created before workspaces existed have jobs and candidates with no company. On startup they
are assigned to a default workspace (JASIPA Labs) whose members are the original demo HR accounts, and
each job's hiring team is set to those members so nobody loses access to work they could already see.
"""
import os
import re
import shutil
import uuid
from typing import Dict, Iterable, List, Optional

from sqlalchemy.orm import Session

from app.auth.security import hash_password
from app.config import settings
from app.database.models import Candidate, CandidateProfile, Company, JobDescription, JobTeamMember, User

COMPANY_ADMIN, RECRUITER, REVIEWER = "COMPANY_ADMIN", "RECRUITER", "REVIEWER"
COMPANY_ROLES = (COMPANY_ADMIN, RECRUITER, REVIEWER)

DEFAULT_COMPANY = {"name": "JASIPA Labs", "slug": "jasipa-labs", "industry": "Technology"}
# (email, name, role, password, platform admin). Same logins as before workspaces existed.
DEFAULT_USERS = [
    ("hr@jasipa.ai", "Sarah Connor", COMPANY_ADMIN, "admin123", True),
    ("recruiter@jasipa.ai", "Sam Recruiter", RECRUITER, "admin123", False),
    ("reviewer@jasipa.ai", "Alex Reviewer", REVIEWER, "reviewer123", False),
]
# A second, independent workspace so company isolation can be demonstrated (created with --demo-accounts).
DEMO_SECOND_COMPANY = {"name": "Northwind Analytics", "slug": "northwind-analytics", "industry": "Data & Analytics"}
DEMO_SECOND_USERS = [("admin@northwind.example", "Priya Natarajan", COMPANY_ADMIN, "northwind123", False)]
DEMO_SECOND_JOB = {
    "title": "Data Analyst", "department": "Analytics",
    "description": "Build dashboards for retail clients.\nWrite SQL to model sales and inventory data.\nPresent insights to account teams.",
    "required_skills": ["SQL", "Excel", "Data Analysis"], "preferred_skills": ["Python", "Tableau"], "min_experience": 1,
    "education_requirement": "Bachelor's degree in a quantitative field",
    "location": "Bengaluru", "work_mode": "REMOTE", "employment_type": "FULL_TIME",
    "salary_min": 700000, "salary_max": 1200000, "salary_currency": "INR",
}


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:48]
    return slug or "company"


def unique_slug(db: Session, name: str) -> str:
    base = slugify(name)
    slug, n = base, 2
    while db.query(Company).filter(Company.slug == slug).first():
        slug, n = f"{base}-{n}", n + 1
    return slug


def create_company(db: Session, name: str, slug: Optional[str] = None, **fields) -> Company:
    company = Company(name=name, slug=slug or unique_slug(db, name), **fields)
    db.add(company)
    db.flush()
    return company


def create_user(db: Session, company: Company, email: str, name: str, role: str, password: str,
                is_platform_admin: bool = False) -> User:
    user = User(company_id=company.company_id, email=email.lower(), name=name, role=role,
                password_hash=hash_password(password), is_platform_admin=is_platform_admin)
    db.add(user)
    db.flush()
    return user


def default_company(db: Session) -> Company:
    company = db.query(Company).filter(Company.slug == DEFAULT_COMPANY["slug"]).first()
    if company is None:
        company = db.query(Company).order_by(Company.created_at.asc()).first()
    return company


def company_admin(db: Session, company_id: str) -> Optional[User]:
    return (db.query(User).filter(User.company_id == company_id, User.role == COMPANY_ADMIN, User.is_active.isnot(False))
            .order_by(User.created_at.asc()).first())


def set_job_team(db: Session, jd: JobDescription, user_ids: Iterable[str], added_by: Optional[str] = None) -> List[str]:
    """Replaces the job's hiring team with the given company members (the owner is implicit)."""
    wanted = []
    for uid in dict.fromkeys(user_ids):
        member = db.query(User).filter(User.user_id == uid, User.company_id == jd.company_id).first()
        if member is None:
            raise ValueError("Team members must belong to the job's company.")
        if uid != jd.owner_user_id:
            wanted.append(uid)
    db.query(JobTeamMember).filter(JobTeamMember.jd_id == jd.jd_id).delete()
    for uid in wanted:
        db.add(JobTeamMember(jd_id=jd.jd_id, user_id=uid, added_by=added_by))
    db.flush()
    return wanted


def assign_job(db: Session, jd: JobDescription, company: Company, owner: Optional[User], whole_company_team: bool = False):
    jd.company_id = company.company_id
    jd.owner_user_id = owner.user_id if owner else None
    jd.status = jd.status or "OPEN"
    db.flush()
    if whole_company_team:
        set_job_team(db, jd, [u.user_id for u in db.query(User).filter(User.company_id == company.company_id).all()])


def copy_resume(db: Session, source, target: Candidate) -> None:
    """Gives an application its own copy of a resume (text, parsed fields and a separate stored file).

    Separate files mean replacing the profile resume never deletes the file a locked application was evaluated on.
    """
    from app.services.resume_parser import extract_preliminary_metadata
    from app.services.resume_service import resume_file_path

    jd = db.query(JobDescription).filter(JobDescription.jd_id == target.target_jd_id).first() if target.target_jd_id else None
    jd_skills = (list(jd.required_skills or []) + list(jd.preferred_skills or [])) if jd else []
    target.resume_text = source.resume_text
    target.resume_hash = source.resume_hash
    target.resume_original_filename = source.resume_original_filename
    meta = extract_preliminary_metadata(source.resume_text or "", jd_skills) if source.resume_text else None
    target.skills_extracted = meta["skills"] if meta else list(source.skills_extracted or [])
    target.experience_years = meta["experience_years"] if meta else source.experience_years
    target.education = meta["education"] if meta else source.education
    target.resume_profile = {**(source.resume_profile or {}), **({k: v for k, v in meta["profile"].items()} if meta else {})}
    src_path = resume_file_path(source)
    old_key = target.resume_file_path
    if src_path:
        key = f"{uuid.uuid4().hex}.{src_path.rsplit('.', 1)[-1]}"
        shutil.copyfile(src_path, os.path.join(settings.UPLOAD_DIR, key))
        target.resume_file_path = key
    else:
        target.resume_file_path = None
    if old_key and old_key != target.resume_file_path and os.path.basename(old_key) == old_key:
        try:
            os.remove(os.path.join(settings.UPLOAD_DIR, old_key))
        except OSError:
            pass


def backfill_job_listings(db: Session) -> int:
    """Fill in location, work mode and job type on jobs created before those fields existed, so filters find them."""
    from app.schemas.job import DEFAULT_LISTING
    from app.services.dataset_import import CATEGORY_LISTINGS
    updated = 0
    for jd in db.query(JobDescription).all():
        if jd.location and jd.location.strip().lower() == "remote":  # Remote is a work mode, not a place.
            jd.location, jd.work_mode = None, "REMOTE"
        listing = DEFAULT_LISTING
        if jd.jd_id.startswith("JD-KAG-"):
            category = CATEGORY_LISTINGS.get(jd.jd_id[len("JD-KAG-"):].replace("_", "-"))
            if category:
                listing = dict(zip(("location", "work_mode", "employment_type"), category[:3]))
        changed = False
        for field, value in listing.items():
            if not getattr(jd, field):
                setattr(jd, field, value)
                changed = True
        updated += changed
    db.flush()
    return updated


def ensure_tenancy(db: Session) -> Dict[str, int]:
    """Idempotent: creates the default workspace and users, then backfills records that predate workspaces."""
    stats = {"companies": 0, "users": 0, "jobs": 0, "candidates": 0, "profiles": 0}
    company = default_company(db)
    if company is None:
        company = create_company(db, slug=DEFAULT_COMPANY["slug"], **{k: v for k, v in DEFAULT_COMPANY.items() if k != "slug"})
        stats["companies"] += 1
    if db.query(User).count() == 0:
        for email, name, role, password, platform in DEFAULT_USERS:
            create_user(db, company, email, name, role, password, platform)
            stats["users"] += 1
    owner = company_admin(db, company.company_id)
    _remap_legacy_reviewer_ids(db)

    for jd in db.query(JobDescription).filter(JobDescription.company_id.is_(None)).all():
        assign_job(db, jd, company, owner, whole_company_team=True)
        stats["jobs"] += 1

    stats["listings"] = backfill_job_listings(db)

    job_company = {jd_id: cid for jd_id, cid in db.query(JobDescription.jd_id, JobDescription.company_id).all()}
    for cand in db.query(Candidate).filter(Candidate.company_id.is_(None)).all():
        if cand.target_jd_id:
            cand.company_id = job_company.get(cand.target_jd_id, company.company_id)
        elif cand.source != "candidate_portal":
            cand.company_id = company.company_id
        else:
            continue  # A portal registration with no application yet belongs to no company.
        stats["candidates"] += 1

    for cand in db.query(Candidate).filter(Candidate.profile_id.is_(None), Candidate.password_hash.isnot(None)).all():
        profile = db.query(CandidateProfile).filter(CandidateProfile.email == cand.email).first()
        if profile is None:
            profile = CandidateProfile(name=cand.name, email=cand.email, phone=cand.phone, password_hash=cand.password_hash,
                                       resume_text=cand.resume_text, resume_hash=cand.resume_hash,
                                       resume_original_filename=cand.resume_original_filename,
                                       resume_profile=cand.resume_profile or {}, skills_extracted=cand.skills_extracted or [],
                                       experience_years=cand.experience_years, education=cand.education)
            db.add(profile)
            db.flush()
            if cand.resume_file_path:
                from app.services.resume_service import resume_file_path
                path = resume_file_path(cand)
                if path:
                    key = f"{uuid.uuid4().hex}.{path.rsplit('.', 1)[-1]}"
                    shutil.copyfile(path, os.path.join(settings.UPLOAD_DIR, key))
                    profile.resume_file_path = key
            stats["profiles"] += 1
        cand.profile_id = profile.profile_id
    db.flush()
    # Entries written before workspaces existed: company_id is outside their (version 2) hash, so it can be filled in.
    from app.database.models import AuditLog
    cand_company = {cid: comp for cid, comp in db.query(Candidate.candidate_id, Candidate.company_id).all()}
    for entry in db.query(AuditLog).filter(AuditLog.company_id.is_(None), AuditLog.hash_version.isnot(None),
                                           AuditLog.hash_version < 3).all():
        jd_id = (entry.input_reference or {}).get("jd_id") if isinstance(entry.input_reference, dict) else None
        entry.company_id = cand_company.get(entry.candidate_id) or job_company.get(jd_id)
    for entry in db.query(AuditLog).filter(AuditLog.company_id.is_(None), AuditLog.hash_version.is_(None)).all():
        entry.company_id = cand_company.get(entry.candidate_id)
    db.commit()
    return stats


# Fixed ids the hard-coded HR accounts used before users were stored in the database.
LEGACY_USER_IDS = {"USR_HR_01": "hr@jasipa.ai", "USR_REC_01": "recruiter@jasipa.ai", "USR_REV_01": "reviewer@jasipa.ai"}


def _remap_legacy_reviewer_ids(db: Session) -> None:
    """Points sign-offs recorded under the old fixed ids at the same people's user rows, so the
    two-reviewer rule still recognises an earlier sign-off by the same person."""
    from app.database.models import HumanReview
    for legacy, email in LEGACY_USER_IDS.items():
        user = db.query(User).filter(User.email == email).first()
        if user:
            db.query(HumanReview).filter(HumanReview.reviewer_id == legacy).update({"reviewer_id": user.user_id})


def seed_second_company(db: Session) -> Company:
    """Creates Northwind Analytics with its own admin and one open job (idempotent)."""
    from app.services.rubric_service import get_or_create_rubric

    company = db.query(Company).filter(Company.slug == DEMO_SECOND_COMPANY["slug"]).first()
    if company is None:
        company = create_company(db, slug=DEMO_SECOND_COMPANY["slug"],
                                 **{k: v for k, v in DEMO_SECOND_COMPANY.items() if k != "slug"})
    admin = None
    for email, name, role, password, platform in DEMO_SECOND_USERS:
        admin = db.query(User).filter(User.email == email).first() or create_user(db, company, email, name, role, password, platform)
    if not db.query(JobDescription).filter(JobDescription.company_id == company.company_id).first():
        jd = JobDescription(rubric_version="1.0", company_id=company.company_id, owner_user_id=admin.user_id, status="OPEN",
                            **DEMO_SECOND_JOB)
        db.add(jd)
        db.commit()
        get_or_create_rubric(db, jd)
    db.commit()
    return company
