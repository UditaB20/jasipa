"""Candidate self-service portal. Every query is scoped to the authenticated candidate's own record."""
import threading
from collections import defaultdict
from typing import Dict, List, Optional

from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.security import require_candidate
from app.config import settings
from sqlalchemy import or_

from app.database.models import Assessment, Candidate, CandidateProfile, Company, JobDescription, SavedJob
from app.services.job_matching import job_fit
from app.services.application_status import candidate_status
from app.services.resume_parser import ordered_sections
from app.services.tenancy import copy_resume
from app.database.session import get_db
from app.schemas.assessment import AnswerItem
from app.schemas.job import EMPLOYMENT_TYPES, JOB_LOCATIONS, WORK_MODES
from app.services.assessment_service import find_question, question_set_for_candidate, sanitize_questions_for_candidate, submit_assessment
from app.services.audit_service import log_event
from app.services.code_sandbox import candidate_view, run_python_tests
from app.services.pipeline_service import screen_candidate
from app.services.resume_parser import ResumeFileError
from app.services.resume_service import ingest_resume, resume_file_path

router = APIRouter(prefix="/candidate", tags=["Candidate Portal"])

# Stages after which the evidence used for the panel must not change underneath it.
LOCKED_STAGES = {"PANEL_EVALUATED", "BIAS_CHECKED", "HUMAN_REVIEW_PENDING", "INFO_REQUESTED", "DECIDED"}
_sample_runs: Dict[str, int] = defaultdict(int)
_sample_lock = threading.Lock()


class CandidateApplyRequest(BaseModel):
    jd_id: str


class CandidateSubmitAssessment(BaseModel):
    answers: List[AnswerItem] = Field(max_length=30)


class RunCodeRequest(BaseModel):
    question_id: str
    code: str = Field(max_length=20000)


class CandidateProfileUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    phone: Optional[str] = Field(None, max_length=40)


ACTIVE_STAGES = ("APPLIED", "RESUME_SCREENED", "TECHNICAL_ASSESSED", "BEHAVIORAL_ASSESSED")


def _me(db: Session, auth_user: dict) -> CandidateProfile:
    """The signed-in person. Older sessions carry only candidate_id; their profile is found through it."""
    profile = None
    if auth_user.get("profile_id"):
        profile = db.query(CandidateProfile).filter(CandidateProfile.profile_id == auth_user["profile_id"]).first()
    elif auth_user.get("candidate_id"):
        cand = db.query(Candidate).filter(Candidate.candidate_id == auth_user["candidate_id"]).first()
        if cand and cand.profile_id:
            profile = db.query(CandidateProfile).filter(CandidateProfile.profile_id == cand.profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Candidate profile not found")
    return profile


def _rows(db: Session, profile: CandidateProfile):
    return db.query(Candidate).filter(Candidate.profile_id == profile.profile_id)


def _applications(db: Session, profile: CandidateProfile) -> List[Candidate]:
    return _rows(db, profile).filter(Candidate.target_jd_id.isnot(None)).order_by(Candidate.updated_at.desc()).all()


def _application(db: Session, profile: CandidateProfile, application_id: Optional[str] = None,
                 required: bool = True) -> Optional[Candidate]:
    """One of the person's applications: the one named, else the most recently active one."""
    apps = _applications(db, profile)
    if application_id:
        app = next((a for a in apps if a.candidate_id == application_id), None)
        if not app:
            raise HTTPException(status_code=404, detail="Application not found")
        return app
    app = next((a for a in apps if a.current_stage not in ("DECIDED",)), None) or (apps[0] if apps else None)
    if not app and required:
        raise HTTPException(status_code=400, detail="Apply to a job before taking assessments.")
    return app


def _job_summary(db: Session, jd_id: Optional[str]) -> dict:
    jd = db.query(JobDescription).filter(JobDescription.jd_id == jd_id).first() if jd_id else None
    company = db.query(Company).filter(Company.company_id == jd.company_id).first() if jd and jd.company_id else None
    return {"job_title": jd.title if jd else "Unknown role", "department": jd.department if jd else None,
            "company_id": company.company_id if company else None, "company_name": company.name if company else None}


def _application_dict(db: Session, app: Candidate) -> dict:
    return {"application_id": app.candidate_id, "candidate_id": app.candidate_id, "jd_id": app.target_jd_id,
            **_job_summary(db, app.target_jd_id), "current_stage": app.current_stage,
            "applied_date": app.created_at.isoformat() if app.created_at else None,
            "updated_at": app.updated_at.isoformat() if app.updated_at else None}


def _profile(db: Session, profile: CandidateProfile) -> dict:
    latest = _application(db, profile, required=False)
    return {
        "profile_id": profile.profile_id,
        "candidate_id": latest.candidate_id if latest else None, "name": profile.name, "email": profile.email,
        "phone": profile.phone, "education": profile.education, "experience_years": profile.experience_years,
        "skills_extracted": profile.skills_extracted or [], "resume_profile": profile.resume_profile or {},
        "resume_filename": profile.resume_original_filename, "has_resume": bool(profile.resume_text),
        "has_original_file": resume_file_path(profile) is not None,
        "resume_sections": ordered_sections(profile.resume_text or ""), "resume_text": profile.resume_text,
        "target_jd_id": latest.target_jd_id if latest else None,
        "current_stage": latest.current_stage if latest else "REGISTERED",
        "applications": [_application_dict(db, a) for a in _applications(db, profile)],
        "created_at": profile.created_at.isoformat() if profile.created_at else None,
    }


def _target_jd(db: Session, cand: Candidate) -> JobDescription:
    jd = db.query(JobDescription).filter(JobDescription.jd_id == cand.target_jd_id).first() if cand.target_jd_id else None
    if not jd:
        raise HTTPException(status_code=400, detail="Apply to a job before taking assessments.")
    return jd


@router.get("/me")
def get_my_profile(auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    return _profile(db, _me(db, auth_user))


@router.put("/profile")
def update_my_profile(payload: CandidateProfileUpdateRequest, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Contact details only. Skills, education and experience come from the uploaded resume so they match the evidence screened."""
    profile = _me(db, auth_user)
    if payload.name is not None:
        name = " ".join(payload.name.split())
        if len(name) < 2:
            raise HTTPException(status_code=422, detail="Name must have at least 2 characters.")
        profile.name = name
    if payload.phone is not None:
        profile.phone = payload.phone.strip() or None
    # Contact details are kept current on every application so recruiters can reach the person.
    for row in _rows(db, profile).all():
        row.name, row.phone = profile.name, profile.phone
    db.commit()
    return _profile(db, profile)


@router.post("/upload-resume")
async def upload_my_resume(file: UploadFile = File(...), auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Replaces the person's resume. Applications that have not reached the panel get the new copy and are re-screened;
    applications already under panel review keep the resume they were evaluated on."""
    profile = _me(db, auth_user)
    data = await file.read(settings.MAX_RESUME_BYTES + 1)
    try:
        parsed = ingest_resume(db, profile, file.filename or "", data)
    except ResumeFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    db.commit()
    updated, locked = [], 0
    for row in _rows(db, profile).all():
        if row.target_jd_id and row.current_stage in LOCKED_STAGES:
            locked += 1
            continue
        if row.target_jd_id and row.current_stage not in ACTIVE_STAGES + ("MANUAL_REVIEW_REQUIRED",):
            continue  # decided or otherwise closed
        copy_resume(db, profile, row)
        if parsed["status"] == "MANUAL_REVIEW_REQUIRED" and row.current_stage in (None, "REGISTERED", "APPLIED"):
            row.current_stage = "MANUAL_REVIEW_REQUIRED"
        elif parsed["status"] != "MANUAL_REVIEW_REQUIRED" and row.current_stage == "MANUAL_REVIEW_REQUIRED":
            row.current_stage = "APPLIED" if row.target_jd_id else "REGISTERED"
        updated.append(row)
    profile.current_stage = "MANUAL_REVIEW_REQUIRED" if parsed["status"] == "MANUAL_REVIEW_REQUIRED" else "REGISTERED"
    db.commit()
    for row in updated:
        log_event(db, stage=row.current_stage, event="Candidate uploaded a resume", agent="ResumeParserService",
                  candidate_id=row.candidate_id, input_reference={"format": parsed["format"], "size_bytes": len(data)},
                  output={"parse_status": parsed["status"], "confidence": parsed["confidence"],
                          "skills_found": len(parsed["profile"].get("skills", []))})
        # An active application is re-screened so the panel always sees the current resume.
        if row.target_jd_id and row.current_stage in ACTIVE_STAGES:
            screen_candidate(db, row, actor="candidate")
    return {"profile": _profile(db, profile), "parse_status": parsed["status"], "locked_applications": locked}


@router.get("/resume")
def download_my_resume(auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """The original file the candidate uploaded, exactly as received."""
    profile = _me(db, auth_user)
    path = resume_file_path(profile)
    if not path:
        raise HTTPException(status_code=404, detail="No uploaded resume file is stored for your profile.")
    media = "application/pdf" if path.endswith(".pdf") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(path, media_type=media, filename=profile.resume_original_filename or f"resume.{path.rsplit('.', 1)[-1]}")


@router.get("/applications")
def get_my_applications(auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    return [_application_dict(db, a) for a in _applications(db, _me(db, auth_user))]


def _open_jobs(db: Session):
    return (db.query(JobDescription).filter(JobDescription.company_id.isnot(None),
                                            or_(JobDescription.status.is_(None), JobDescription.status == "OPEN"))
            .order_by(JobDescription.created_at.desc()).all())


def _job_card(job: JobDescription, companies: Dict[str, Company], applied: Dict[str, str], saved: set, fit: Optional[dict]) -> dict:
    company = companies.get(job.company_id)
    return {"jd_id": job.jd_id, "title": job.title, "department": job.department, "description": job.description,
            "required_skills": job.required_skills or [], "preferred_skills": job.preferred_skills or [],
            "min_experience": job.min_experience, "education_requirement": job.education_requirement,
            "company_id": job.company_id, "company_name": company.name if company else None,
            "company_industry": company.industry if company else None,
            "location": job.location, "work_mode": job.work_mode, "employment_type": job.employment_type,
            "salary_min": job.salary_min, "salary_max": job.salary_max, "salary_currency": job.salary_currency,
            "posted_at": job.created_at.isoformat() if job.created_at else None,
            "applied": job.jd_id in applied, "application_id": applied.get(job.jd_id), "saved": job.jd_id in saved,
            "fit": fit}


def _context(db: Session, profile: CandidateProfile):
    applied = {a.target_jd_id: a.candidate_id for a in _applications(db, profile)}
    saved = {row.jd_id for row in db.query(SavedJob).filter(SavedJob.profile_id == profile.profile_id).all()}
    companies = {c.company_id: c for c in db.query(Company).all()}
    return applied, saved, companies


def _fit(profile: CandidateProfile, job: JobDescription) -> dict:
    return job_fit(profile.resume_text, profile.resume_hash, profile.experience_years or 0.0, job)


@router.get("/applications/{application_id}/status")
def get_application_status(application_id: str, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Where this application is, when each step happened, what comes next and how it is handled. No scores."""
    return candidate_status(db, _application(db, _me(db, auth_user), application_id))


@router.get("/jobs")
def get_open_jobs(auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Open roles from every company, with whether the candidate already applied or saved them."""
    profile = _me(db, auth_user)
    applied, saved, companies = _context(db, profile)
    return [_job_card(j, companies, applied, saved, None) for j in _open_jobs(db)]


def _matches_text(job: JobDescription, company: Optional[Company], q: str) -> bool:
    haystack = " ".join([job.title or "", job.department or "", job.description or "", company.name if company else "",
                         " ".join(job.required_skills or []), " ".join(job.preferred_skills or [])]).lower()
    return all(term in haystack for term in q.lower().split())


@router.get("/opportunities")
def search_opportunities(q: Optional[str] = Query(None, max_length=200), location: Optional[str] = Query(None, max_length=120),
                         work_mode: Optional[str] = None, employment_type: Optional[str] = None,
                         company_id: Optional[str] = None, skill: Optional[List[str]] = Query(None),
                         max_experience: Optional[float] = Query(None, ge=0, le=60), min_salary: Optional[int] = Query(None, ge=0),
                         saved_only: bool = False, hide_applied: bool = False,
                         sort: Literal["relevance", "newest", "salary"] = "relevance",
                         auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Every open role across companies, filterable, each with the candidate's fit and why."""
    profile = _me(db, auth_user)
    applied, saved, companies = _context(db, profile)
    all_jobs = _open_jobs(db)
    wanted_skills = [s.strip().lower() for s in (skill or []) if s.strip()]
    results = []
    for job in all_jobs:
        company = companies.get(job.company_id)
        if q and not _matches_text(job, company, q):
            continue
        if location and (job.location or "").lower() != location.strip().lower():
            continue
        if work_mode and (job.work_mode or "") != work_mode:
            continue
        if employment_type and (job.employment_type or "") != employment_type:
            continue
        if company_id and job.company_id != company_id:
            continue
        if max_experience is not None and (job.min_experience or 0) > max_experience:
            continue
        if min_salary is not None and (job.salary_max or job.salary_min or 0) < min_salary:
            continue
        job_skills = {s.lower() for s in (job.required_skills or []) + (job.preferred_skills or [])}
        if wanted_skills and not all(s in job_skills for s in wanted_skills):
            continue
        if saved_only and job.jd_id not in saved:
            continue
        if hide_applied and job.jd_id in applied:
            continue
        results.append(_job_card(job, companies, applied, saved, _fit(profile, job)))
    if sort == "relevance":
        results.sort(key=lambda r: -(r["fit"]["score"] or 0) if r["fit"]["available"] else 0)
    elif sort == "salary":
        results.sort(key=lambda r: -(r["salary_max"] or r["salary_min"] or 0))
    facets = {
        "locations": JOB_LOCATIONS + sorted({j.location for j in all_jobs if j.location}
                                             - set(JOB_LOCATIONS), key=str.lower),
        "companies": sorted(({"company_id": c.company_id, "name": c.name} for c in companies.values()
                             if any(j.company_id == c.company_id for j in all_jobs)), key=lambda c: c["name"]),
        "skills": sorted({s for j in all_jobs for s in (j.required_skills or [])}, key=str.lower),
        "work_modes": WORK_MODES,
        "employment_types": EMPLOYMENT_TYPES,
    }
    return {"total": len(results), "open_jobs": len(all_jobs), "saved_count": len(saved), "results": results,
            "facets": facets, "has_resume": bool(profile.resume_text)}


@router.get("/recommendations")
def recommended_jobs(limit: int = Query(10, ge=1, le=50), auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Open roles the candidate has not applied to, ranked by fit, each with strengths and skill gaps."""
    profile = _me(db, auth_user)
    if not profile.resume_text:
        return {"has_resume": False, "results": [], "notice": "Upload your resume to get recommendations."}
    applied, saved, companies = _context(db, profile)
    cards = [_job_card(j, companies, applied, saved, _fit(profile, j)) for j in _open_jobs(db) if j.jd_id not in applied]
    cards.sort(key=lambda r: (-(r["fit"]["score"] or 0), r["title"]))
    worth = [c for c in cards if c["fit"]["band"] != "STRETCH"]
    return {"has_resume": True, "results": (worth or cards)[:limit],
            "notice": "Ranked by how well your resume matches each role's required skills, preferred skills and experience. "
                      "This guidance is only shown to you; recruiters evaluate your application separately."}


class SaveJobRequest(BaseModel):
    jd_id: str


@router.post("/saved-jobs", status_code=201)
def save_job(payload: SaveJobRequest, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    profile = _me(db, auth_user)
    jd = db.query(JobDescription).filter(JobDescription.jd_id == payload.jd_id, JobDescription.company_id.isnot(None)).first()
    if not jd:
        raise HTTPException(status_code=404, detail="Job not found")
    if not db.query(SavedJob).filter(SavedJob.profile_id == profile.profile_id, SavedJob.jd_id == jd.jd_id).first():
        db.add(SavedJob(profile_id=profile.profile_id, jd_id=jd.jd_id))
        db.commit()
    return {"jd_id": jd.jd_id, "saved": True}


@router.delete("/saved-jobs/{jd_id}")
def unsave_job(jd_id: str, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    profile = _me(db, auth_user)
    db.query(SavedJob).filter(SavedJob.profile_id == profile.profile_id, SavedJob.jd_id == jd_id).delete()
    db.commit()
    return {"jd_id": jd_id, "saved": False}


@router.post("/apply")
def apply_to_job(payload: CandidateApplyRequest, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Creates an application owned by the job's company. Only that company's hiring team for the job can see it."""
    profile = _me(db, auth_user)
    jd = db.query(JobDescription).filter(JobDescription.jd_id == payload.jd_id).first()
    if not jd or not jd.company_id:
        raise HTTPException(status_code=404, detail="Job not found")
    if (jd.status or "OPEN") != "OPEN":
        raise HTTPException(status_code=409, detail="This job is no longer accepting applications.")
    if any(a.target_jd_id == jd.jd_id for a in _applications(db, profile)):
        raise HTTPException(status_code=409, detail="You have already applied to this job.")
    if not profile.resume_text or len(profile.resume_text.strip()) < 50:
        raise HTTPException(status_code=422, detail="Upload your resume (PDF or DOCX) before applying.")

    # The registration placeholder becomes the first application; later applications get their own record.
    cand = _rows(db, profile).filter(Candidate.target_jd_id.is_(None)).first()
    if cand is None:
        cand = Candidate(name=profile.name, email=profile.email, phone=profile.phone, profile_id=profile.profile_id,
                         source="candidate_portal", skills_extracted=[], resume_profile={})
        db.add(cand)
    cand.target_jd_id = jd.jd_id
    cand.company_id = jd.company_id
    copy_resume(db, profile, cand)
    cand.current_stage = "MANUAL_REVIEW_REQUIRED" if profile.current_stage == "MANUAL_REVIEW_REQUIRED" else "APPLIED"
    db.commit()
    log_event(db, stage="APPLIED", event=f"Candidate applied for {jd.title}", agent="CandidatePortal",
              candidate_id=cand.candidate_id, input_reference={"jd_id": jd.jd_id})
    if cand.current_stage == "APPLIED":
        screen_candidate(db, cand, jd, actor="candidate")
    # Generate (or load) the role's question set now and pin it to this applicant.
    cand.assigned_question_set_id = None
    question_set_for_candidate(db, cand, jd)
    return {"status": "success", "message": f"Application submitted for {jd.title}.", "current_stage": cand.current_stage,
            "application_id": cand.candidate_id, "candidate_id": cand.candidate_id}


@router.get("/assessments")
def get_my_assessments(application_id: Optional[str] = None, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    cand = _application(db, _me(db, auth_user), application_id, required=False)
    if not cand:
        return {"candidate_id": None, "jd_id": None, "job_title": None, "available": False,
                "technical": {"completed": False, "questions": []}, "behavioral": {"completed": False, "questions": []}}
    jd = _target_jd(db, cand)
    question_set = question_set_for_candidate(db, cand, jd)

    def completed(test_type: str) -> bool:
        return db.query(Assessment).filter(Assessment.candidate_id == cand.candidate_id, Assessment.jd_id == jd.jd_id,
                                           Assessment.test_type == test_type).first() is not None

    return {
        "candidate_id": cand.candidate_id, "jd_id": jd.jd_id, "job_title": jd.title, "available": True,
        "technical": {"completed": completed("TECHNICAL"), "questions": sanitize_questions_for_candidate(question_set.technical_questions)},
        "behavioral": {"completed": completed("BEHAVIORAL"), "questions": sanitize_questions_for_candidate(question_set.behavioral_questions)},
    }


@router.post("/assessments/run-code")
def run_sample_tests(payload: RunCodeRequest, application_id: Optional[str] = None,
                     auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    """Runs the candidate's draft against the visible example tests only. Not scored or stored."""
    cand = _application(db, _me(db, auth_user), application_id)
    jd = _target_jd(db, cand)
    question = find_question(question_set_for_candidate(db, cand, jd).technical_questions, payload.question_id)
    if not question or question.get("type") != "coding":
        raise HTTPException(status_code=404, detail="Coding question not found")
    key = f"{cand.candidate_id}:{payload.question_id}"
    with _sample_lock:
        if _sample_runs[key] >= settings.SANDBOX_SAMPLE_RUNS_PER_QUESTION:
            raise HTTPException(status_code=429, detail="You have reached the limit of practice runs for this question.")
        _sample_runs[key] += 1
        remaining = settings.SANDBOX_SAMPLE_RUNS_PER_QUESTION - _sample_runs[key]
    visible = [t for t in question["coding"].get("tests", []) if not t.get("hidden")]
    result = run_python_tests(payload.code, question["coding"]["function_name"], visible)
    return {**candidate_view(result, visible), "runs_remaining": remaining}


def _submit(test_type: str, payload: CandidateSubmitAssessment, auth_user: dict, db: Session, application_id: Optional[str] = None):
    cand = _application(db, _me(db, auth_user), application_id)
    jd = _target_jd(db, cand)
    exists = db.query(Assessment).filter(Assessment.candidate_id == cand.candidate_id, Assessment.jd_id == jd.jd_id,
                                         Assessment.test_type == test_type).first()
    if exists:
        raise HTTPException(status_code=409, detail=f"Your {test_type.lower()} assessment has already been submitted.")
    try:
        submit_assessment(db, cand, jd, test_type, [a.model_dump() for a in payload.answers])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"status": "RECEIVED", "message": f"Your {test_type.lower()} assessment was submitted."}


@router.post("/submit-technical")
def submit_my_technical_assessment(payload: CandidateSubmitAssessment, application_id: Optional[str] = None,
                                   auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    return _submit("TECHNICAL", payload, auth_user, db, application_id)


@router.post("/submit-behavioral")
def submit_my_behavioral_assessment(payload: CandidateSubmitAssessment, application_id: Optional[str] = None,
                                    auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    return _submit("BEHAVIORAL", payload, auth_user, db, application_id)


TIMELINE = [
    ("APPLIED", "Application submitted"),
    ("RESUME_SCREENED", "Resume reviewed"),
    ("TECHNICAL_ASSESSED", "Technical assessment"),
    ("BEHAVIORAL_ASSESSED", "Behavioral assessment"),
    ("HUMAN_REVIEW_PENDING", "Hiring team review"),
    ("DECIDED", "Decision"),
]
STAGE_TO_STEP = {"REGISTERED": -1, "APPLIED": 0, "MANUAL_REVIEW_REQUIRED": 0, "RESUME_SCREENED": 1, "TECHNICAL_ASSESSED": 2,
                 "BEHAVIORAL_ASSESSED": 3, "PANEL_EVALUATED": 4, "BIAS_CHECKED": 4, "HUMAN_REVIEW_PENDING": 4,
                 "INFO_REQUESTED": 4, "DECIDED": 5}


@router.get("/timeline")
def get_my_timeline(application_id: Optional[str] = None, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    cand = _application(db, _me(db, auth_user), application_id, required=False)
    if not cand:
        return {"candidate_id": None, "current_stage": "REGISTERED", "info_requested": False,
                "timeline": [{"stage": stage, "label": label, "status": "UPCOMING"} for stage, label in TIMELINE]}
    current = STAGE_TO_STEP.get(cand.current_stage, 0)
    items = [{"stage": stage, "label": label,
              "status": "COMPLETED" if i < current or (i == current and stage == "DECIDED") else "CURRENT" if i == current else "UPCOMING"}
             for i, (stage, label) in enumerate(TIMELINE)]
    return {"candidate_id": cand.candidate_id, "application_id": cand.candidate_id, "jd_id": cand.target_jd_id,
            **_job_summary(db, cand.target_jd_id), "current_stage": cand.current_stage, "timeline": items,
            "info_requested": cand.current_stage == "INFO_REQUESTED"}
