from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
from app.database.session import get_db
from app.database.models import JobDescription, Rubric
from app.schemas.job import JobDescriptionCreate, JobDescriptionResponse, JobDescriptionUpdate
from app.schemas.rubric import RubricResponse, RubricUpdate
from app.services.rubric_service import get_or_create_rubric, next_version
from app.services.audit_service import log_event
from app.auth.security import require_hr
from app.database.models import JobTeamMember, User
from app.services.access import can_manage_job, company_jobs, get_job, require_job_manager
from app.services.tenancy import set_job_team
from pydantic import BaseModel, Field
from typing import Literal


class JobStatusUpdate(BaseModel):
    status: Literal["OPEN", "CLOSED"]


class JobTeamUpdate(BaseModel):
    user_ids: List[str] = Field(default_factory=list, max_length=50)
    owner_user_id: str | None = None

router = APIRouter(prefix="/jobs", tags=["Job Descriptions"])

@router.post("/", response_model=JobDescriptionResponse)
def create_job_description(
    payload: JobDescriptionCreate, 
    current_user: dict = Depends(require_hr),
    db: Session = Depends(get_db)
):
    jd = JobDescription(
        title=payload.title,
        department=payload.department,
        description=payload.description,
        required_skills=payload.required_skills,
        preferred_skills=payload.preferred_skills or [],
        min_experience=payload.min_experience,
        education_requirement=payload.education_requirement,
        rubric_version="1.0",
        company_id=current_user["company_id"],
        owner_user_id=current_user["user_id"],
        status="OPEN",
        location=payload.location, work_mode=payload.work_mode, employment_type=payload.employment_type,
        salary_min=payload.salary_min, salary_max=payload.salary_max, salary_currency=payload.salary_currency,
    )
    db.add(jd)
    db.flush()
    try:
        set_job_team(db, jd, payload.team_user_ids, added_by=current_user["user_id"])
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    db.commit()
    db.refresh(jd)

    # Automatically generate anchored rubric
    rubric = get_or_create_rubric(db, jd)

    log_event(
        db,
        stage="JD_CREATED",
        event=f"Job created: {jd.title}",
        agent=f"HR ({current_user.get('name') or current_user['email']})",
        input_reference={"jd_id": jd.jd_id, "title": jd.title},
        output={"rubric_version": rubric.version, "criteria": rubric.criteria},
        rubric_version=rubric.version
    )

    return jd

@router.get("/", response_model=List[JobDescriptionResponse])
def list_job_descriptions(current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    return company_jobs(db, current_user).order_by(JobDescription.created_at.desc()).all()

@router.get("/{jd_id}", response_model=JobDescriptionResponse)
def get_job_description(jd_id: str, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    return get_job(db, current_user, jd_id)

@router.get("/{jd_id}/rubric", response_model=RubricResponse)
def get_job_rubric(jd_id: str, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    rubric = get_or_create_rubric(db, get_job(db, current_user, jd_id))
    return rubric

@router.put("/{jd_id}/rubric", response_model=RubricResponse)
def update_job_rubric(
    jd_id: str,
    payload: RubricUpdate,
    current_user: dict = Depends(require_hr),
    db: Session = Depends(get_db)
):
    """
    Allows authorized HR to customize the AI-generated scoring rubric, weights,
    and competency criteria for a specific job description.
    """
    jd = require_job_manager(db, current_user, get_job(db, current_user, jd_id))

    current = get_or_create_rubric(db, jd)
    # Edits create a new rubric version; earlier versions stay intact because past decisions reference them.
    rubric = Rubric(jd_id=jd.jd_id, version=current.version, resume_weight=current.resume_weight,
                    skill_weight=current.skill_weight, culture_weight=current.culture_weight,
                    criteria=dict(current.criteria or {}))

    # Validate weights if provided
    r_w = payload.resume_weight if payload.resume_weight is not None else rubric.resume_weight
    s_w = payload.skill_weight if payload.skill_weight is not None else rubric.skill_weight
    c_w = payload.culture_weight if payload.culture_weight is not None else rubric.culture_weight

    if any(w is None or w < 0 or w > 1 for w in (r_w, s_w, c_w)):
        raise HTTPException(status_code=400, detail="Each weight must be between 0 and 1.")
    total_weight = round(r_w + s_w + c_w, 2)
    if not (0.98 <= total_weight <= 1.02):
        raise HTTPException(
            status_code=400, 
            detail=f"Total weights must sum to 1.0 (100%). Current sum: {total_weight}"
        )

    rubric.resume_weight = r_w
    rubric.skill_weight = s_w
    rubric.culture_weight = c_w

    if payload.criteria is not None:
        updated_criteria = dict(payload.criteria)

        # 1. Validate Technical Scoring criteria
        tech_crit = updated_criteria.get("technical_scoring")
        if tech_crit and isinstance(tech_crit, dict):
            threshold = tech_crit.get("passing_threshold")
            if threshold is not None:
                if not (0 <= float(threshold) <= 100):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Technical passing threshold must be between 0 and 100%. Current value: {threshold}%"
                    )
            
            mcq = tech_crit.get("mcq_weight")
            coding = tech_crit.get("coding_weight")
            sa = tech_crit.get("short_answer_weight")
            if mcq is not None and coding is not None and sa is not None:
                sub_sum = round(float(mcq) + float(coding) + float(sa), 2)
                if not (99 <= sub_sum <= 101):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Technical task sub-weights (MCQ {mcq}% + Coding {coding}% + Short Answer {sa}%) must sum to 100%. Current sum: {sub_sum}%"
                    )

        # 2. Validate Behavioral Competencies
        beh_crit = updated_criteria.get("behavioral_scoring")
        if beh_crit and isinstance(beh_crit, dict):
            competencies = beh_crit.get("competencies", [])
            if competencies:
                for c in competencies:
                    pts = float(c.get("max_points") or 0)
                    if pts <= 0:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Each competency must have max_points > 0. Found '{c.get('competency')}' with {pts} pts."
                        )
                pts_sum = round(sum(float(c.get("max_points") or 0) for c in competencies), 2)
                if not (99 <= pts_sum <= 101):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Behavioral competencies must sum to 100 points. Current sum: {pts_sum} pts across {len(competencies)} competencies."
                    )
                beh_crit["total_points"] = int(round(pts_sum))

        # Ensure top-level weights inside criteria match the model weights
        updated_criteria["weights"] = {
            "resume_fit": r_w,
            "technical_skill": s_w,
            "behavioral_fit": c_w
        }
        rubric.criteria = updated_criteria

    else:
        current_crit = dict(rubric.criteria or {})
        current_crit["weights"] = {
            "resume_fit": r_w,
            "technical_skill": s_w,
            "behavioral_fit": c_w
        }
        rubric.criteria = current_crit

    rubric.version = next_version(db, jd.jd_id, current.version)
    jd.rubric_version = rubric.version
    db.add(rubric)
    db.commit()
    db.refresh(rubric)

    log_event(
        db,
        stage="JD_RUBRIC_UPDATED",
        event=f"Rubric updated for {jd.title}: v{current.version} -> v{rubric.version}",
        agent=f"HR ({current_user.get('name') or current_user['email']})",
        candidate_id=None,
        input_reference={"jd_id": jd.jd_id, "version": rubric.version, "previous_version": current.version},
        output={
            "resume_weight": rubric.resume_weight,
            "skill_weight": rubric.skill_weight,
            "culture_weight": rubric.culture_weight,
            "criteria": rubric.criteria
        },
        rubric_version=rubric.version
    )

    return rubric



@router.get("/{jd_id}/rubrics", response_model=List[RubricResponse])
def list_rubric_versions(jd_id: str, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Full rubric history for a job, oldest first."""
    get_job(db, current_user, jd_id)
    return db.query(Rubric).filter(Rubric.jd_id == jd_id).order_by(Rubric.created_at.asc()).all()


def _team_payload(db: Session, current_user: dict, jd: JobDescription) -> dict:
    members = {u.user_id: u for u in db.query(User).filter(User.company_id == jd.company_id).all()}
    team_ids = [row.user_id for row in db.query(JobTeamMember).filter(JobTeamMember.jd_id == jd.jd_id).all()]
    person = lambda uid: {"user_id": uid, "name": members[uid].name, "email": members[uid].email, "role": members[uid].role} if uid in members else None
    return {"jd_id": jd.jd_id, "status": jd.status or "OPEN", "owner": person(jd.owner_user_id),
            "team": [p for p in (person(uid) for uid in team_ids) if p], "can_manage": can_manage_job(db, current_user, jd)}


@router.get("/{jd_id}/team")
def get_job_team(jd_id: str, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Owner and hiring team: the people (with company admins) who see this job's applications."""
    return _team_payload(db, current_user, get_job(db, current_user, jd_id))


@router.put("/{jd_id}/team")
def update_job_team(jd_id: str, payload: JobTeamUpdate, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    jd = require_job_manager(db, current_user, get_job(db, current_user, jd_id))
    if payload.owner_user_id and payload.owner_user_id != jd.owner_user_id:
        if not db.query(User).filter(User.user_id == payload.owner_user_id, User.company_id == jd.company_id).first():
            raise HTTPException(status_code=422, detail="The owner must belong to the job's company.")
        jd.owner_user_id = payload.owner_user_id
    try:
        team = set_job_team(db, jd, payload.user_ids, added_by=current_user["user_id"])
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    db.commit()
    log_event(db, stage="JD_TEAM_UPDATED", event=f"Hiring team updated for {jd.title}", agent=f"HR ({current_user['name']})",
              input_reference={"jd_id": jd.jd_id, "owner_user_id": jd.owner_user_id, "team_user_ids": team}, model_name="n/a")
    return _team_payload(db, current_user, jd)


@router.patch("/{jd_id}/status", response_model=JobDescriptionResponse)
def update_job_status(jd_id: str, payload: JobStatusUpdate, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Closing a job stops new applications; existing applications continue through the pipeline."""
    jd = require_job_manager(db, current_user, get_job(db, current_user, jd_id))
    previous = jd.status or "OPEN"
    jd.status = payload.status
    db.commit()
    db.refresh(jd)
    log_event(db, stage="JD_STATUS_CHANGED", event=f"{jd.title}: {previous} -> {jd.status}", agent=f"HR ({current_user['name']})",
              input_reference={"jd_id": jd.jd_id, "previous": previous, "status": jd.status}, model_name="n/a")
    return jd


class JobDetailsUpdate(BaseModel):
    location: str | None = Field(None, max_length=120)
    work_mode: Literal["ONSITE", "HYBRID", "REMOTE"] | None = None
    employment_type: Literal["FULL_TIME", "PART_TIME", "CONTRACT", "INTERNSHIP"] | None = None
    salary_min: int | None = Field(None, ge=0, le=100_000_000)
    salary_max: int | None = Field(None, ge=0, le=100_000_000)
    salary_currency: str | None = Field(None, max_length=3)


@router.patch("/{jd_id}/details", response_model=JobDescriptionResponse)
def update_job_details(jd_id: str, payload: JobDetailsUpdate, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Location, work mode, employment type and salary range. These do not affect scoring."""
    jd = require_job_manager(db, current_user, get_job(db, current_user, jd_id))
    changes = payload.model_dump(exclude_unset=True)
    merged = {k: changes.get(k, getattr(jd, k)) for k in ("salary_min", "salary_max")}
    if merged["salary_min"] is not None and merged["salary_max"] is not None and merged["salary_min"] > merged["salary_max"]:
        raise HTTPException(status_code=422, detail="Minimum salary cannot be above the maximum.")
    for key, value in changes.items():
        if isinstance(value, str):
            value = " ".join(value.split()) or None
            if key == "salary_currency" and value:
                value = value.upper()
        setattr(jd, key, value)
    db.commit()
    db.refresh(jd)
    log_event(db, stage="JD_DETAILS_UPDATED", event=f"Listing details updated for {jd.title}", agent=f"HR ({current_user['name']})",
              input_reference={"jd_id": jd.jd_id, **changes}, model_name="n/a")
    return jd


@router.get("/{jd_id}/pipeline")
def get_job_pipeline(jd_id: str, current_user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Applicants for this job by step, pre-ranked. Only the job's owner, hiring team and company admins see applicants."""
    from app.database.models import Candidate
    from app.services.access import visible_candidates
    from app.services.application_status import job_pipeline
    jd = get_job(db, current_user, jd_id)
    candidates = visible_candidates(db, current_user).filter(Candidate.target_jd_id == jd.jd_id).all()
    return job_pipeline(db, jd, candidates)
