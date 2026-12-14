"""Transparent application status for candidates, and the ranked pipeline view for recruiters.

Candidates see where each application is, when it got there, what happens next, how it is being handled
(same assessment as every applicant, fairness check, a person decides, every step audited) and, once a person
has decided, the outcome with resume-evidence feedback. They never see scores, rankings, cohort data or
reviewer notes: only plain-language stages and what their own resume showed.
"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.database.models import (
    ApplicationEvent, AuditLog, BiasCheck, Candidate, Company, HumanReview, JobDescription, PanelDecision, ScreeningResult,
)

# Candidate-facing steps, in order, and which internal stages belong to each.
STEPS = [
    ("APPLIED", "Application received", ("APPLIED", "MANUAL_REVIEW_REQUIRED")),
    ("RESUME_SCREENED", "Resume reviewed", ("RESUME_SCREENED",)),
    ("ASSESSMENTS", "Assessments", ("TECHNICAL_ASSESSED", "BEHAVIORAL_ASSESSED")),
    ("EVALUATED", "Evaluation and fairness check", ("PANEL_EVALUATED", "BIAS_CHECKED")),
    ("HUMAN_REVIEW", "Hiring team review", ("HUMAN_REVIEW_PENDING", "INFO_REQUESTED")),
    ("DECIDED", "Decision", ("DECIDED",)),
]
STEP_OF = {stage: i for i, (_, _, stages) in enumerate(STEPS) for stage in stages}

COPY = {
    "APPLIED": ("Application received", "Your application reached the hiring team for this role. Only this company's hiring team can see it."),
    "MANUAL_REVIEW_REQUIRED": ("Resume needs a manual check", "Part of your resume was hard to read automatically, so a recruiter will read it directly."),
    "RESUME_SCREENED": ("Resume reviewed", "Your resume was compared with the role's published requirements."),
    "TECHNICAL_ASSESSED": ("Technical assessment received", "Your technical answers were received and checked."),
    "BEHAVIORAL_ASSESSED": ("Behavioral assessment received", "Your behavioral answers were received. Your assessments are complete."),
    "PANEL_EVALUATED": ("Evaluation complete", "Your resume and both assessments were combined into one evaluation."),
    "BIAS_CHECKED": ("Fairness check recorded", "A fairness check ran on the evaluation before anyone on the hiring team decides."),
    "HUMAN_REVIEW_PENDING": ("With the hiring team", "A person on the hiring team is reviewing your application. No automated system makes this decision."),
    "INFO_REQUESTED": ("More information requested", "The hiring team needs more information before deciding."),
    "DECIDED": ("Decision made", "The hiring team has made a decision."),
}

NEXT = {
    "APPLIED": "Your resume is being reviewed against the role's requirements.",
    "MANUAL_REVIEW_REQUIRED": "A recruiter will read your resume. You can also upload a clearer PDF or DOCX from your profile.",
    "RESUME_SCREENED": "Complete the technical and behavioral assessments for this role.",
    "TECHNICAL_ASSESSED": "Complete the behavioral assessment.",
    "BEHAVIORAL_ASSESSED": "The hiring team runs the evaluation of your resume and assessments.",
    "PANEL_EVALUATED": "A person on the hiring team reviews the evaluation.",
    "BIAS_CHECKED": "A person on the hiring team reviews the evaluation.",
    "HUMAN_REVIEW_PENDING": "The hiring team decides. You will see the outcome here and in your messages.",
    "INFO_REQUESTED": "Look out for a message from the recruiter about what they need.",
    "DECIDED": None,
}

OUTCOMES = {
    "APPROVE": ("MOVING_FORWARD", "You're moving forward", "The hiring team decided to move forward with your application. They will contact you about next steps."),
    "REJECT": ("NOT_SELECTED", "Not moving forward", "The hiring team decided not to move forward with your application for this role."),
    "REQUEST_MORE_INFORMATION": ("INFO_REQUESTED", "More information requested", "The hiring team needs more information before deciding."),
}

# Stages recorded by the decision endpoint itself (with the outcome and the team's message).
_DECISION_STAGES = {"DECIDED", "INFO_REQUESTED"}


@event.listens_for(Candidate.current_stage, "set")
def _record_stage_change(target: Candidate, value, oldvalue, initiator):
    """Every stage change, wherever it happens in the pipeline, becomes a timestamped candidate-facing event."""
    if value == oldvalue or value in (None, "REGISTERED") or value in _DECISION_STAGES or value not in COPY:
        return
    if oldvalue is not None and not isinstance(oldvalue, str):  # SQLAlchemy NO_VALUE / NEVER_SET on new objects
        oldvalue = None
    title, message = COPY[value]
    target.events.append(ApplicationEvent(stage=value, previous_stage=oldvalue, title=title, message=message,
                                          created_at=datetime.utcnow()))


def record_decision_event(db: Session, cand: Candidate, decision: str, candidate_message: Optional[str]) -> ApplicationEvent:
    outcome, title, message = OUTCOMES[decision]
    if candidate_message:
        message = f"{message}\n\nMessage from the hiring team: {candidate_message.strip()}"
    entry = ApplicationEvent(candidate_id=cand.candidate_id, stage="DECIDED" if decision != "REQUEST_MORE_INFORMATION" else "INFO_REQUESTED",
                             title=title, message=message, outcome=outcome, created_at=datetime.utcnow())
    db.add(entry)
    db.commit()
    return entry


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def candidate_status(db: Session, cand: Candidate) -> Dict[str, Any]:
    jd = db.query(JobDescription).filter(JobDescription.jd_id == cand.target_jd_id).first()
    company = db.query(Company).filter(Company.company_id == cand.company_id).first() if cand.company_id else None
    events = list(cand.events or [])
    current_step = STEP_OF.get(cand.current_stage, 0)
    reached: Dict[int, datetime] = {0: cand.created_at}
    for ev in events:
        step = STEP_OF.get(ev.stage)
        if step is not None and step not in reached:
            reached[step] = ev.created_at
    steps = []
    for i, (key, label, _) in enumerate(STEPS):
        done = i < current_step or (i == current_step and cand.current_stage == "DECIDED")
        steps.append({"key": key, "label": label, "status": "COMPLETED" if done else "CURRENT" if i == current_step else "UPCOMING",
                      "reached_at": _iso(reached.get(i)) if i <= current_step else None})

    decision_event = next((ev for ev in reversed(events) if ev.outcome), None)
    title, message = COPY.get(cand.current_stage, ("In progress", None))
    if decision_event and cand.current_stage in _DECISION_STAGES:
        title, message = decision_event.title, decision_event.message
    last_update = max([e.created_at for e in events if e.created_at] + [cand.created_at], default=cand.created_at)

    feedback = None
    if cand.current_stage == "DECIDED":
        screening = (db.query(ScreeningResult).filter(ScreeningResult.candidate_id == cand.candidate_id)
                     .order_by(ScreeningResult.created_at.desc()).first())
        if screening:
            feedback = {"strengths": [f"Your resume showed: {', '.join(screening.matched_requirements)}."] if screening.matched_requirements else [],
                        "gaps": [f"The team found no resume evidence for: {', '.join(screening.missing_requirements)}."] if screening.missing_requirements else [],
                        "note": "Based on the role's published requirements and what your resume showed."}

    has_panel = db.query(PanelDecision.decision_id).filter(PanelDecision.candidate_id == cand.candidate_id).first() is not None
    has_bias = db.query(BiasCheck.check_id).filter(BiasCheck.candidate_id == cand.candidate_id).first() is not None
    human = db.query(HumanReview.review_id).filter(HumanReview.candidate_id == cand.candidate_id, HumanReview.is_final.isnot(False)).first() is not None
    audit_entries = db.query(AuditLog).filter(AuditLog.candidate_id == cand.candidate_id).count()
    return {
        "application_id": cand.candidate_id, "jd_id": cand.target_jd_id, "job_title": jd.title if jd else None,
        "company_name": company.name if company else None, "current_stage": cand.current_stage,
        "applied_at": _iso(cand.created_at), "last_update_at": _iso(last_update),
        "days_since_update": (datetime.utcnow() - last_update).days if last_update else None,
        "status": {"title": title, "message": message, "outcome": decision_event.outcome if decision_event and cand.current_stage in _DECISION_STAGES else None},
        "next_step": NEXT.get(cand.current_stage), "steps": steps,
        "events": [{"stage": e.stage, "title": e.title, "message": e.message, "outcome": e.outcome, "at": _iso(e.created_at)}
                   for e in reversed(events)],
        "feedback": feedback,
        "assurances": [
            {"key": "same_assessment", "done": bool(cand.assigned_question_set_id),
             "text": "You get the same assessment as every other applicant for this role."},
            {"key": "fairness_check", "done": has_panel and has_bias,
             "text": "A fairness check runs on every evaluation before a decision."},
            {"key": "human_decision", "done": human,
             "text": "A person on the hiring team makes the decision. Automated scoring never rejects or hires anyone."},
            {"key": "audit_trail", "done": audit_entries > 0,
             "text": f"Every step is recorded in a tamper-evident audit log ({audit_entries} entries so far)."},
        ],
    }


def job_pipeline(db: Session, jd: JobDescription, candidates: List[Candidate]) -> Dict[str, Any]:
    """Recruiter board for one job: applicants per step, pre-ranked by the panel's merged score (else screening score)."""
    columns = [{"key": key, "label": label, "applicants": []} for key, label, _ in STEPS]
    now = datetime.utcnow()
    for cand in candidates:
        panel = (db.query(PanelDecision).filter(PanelDecision.candidate_id == cand.candidate_id)
                 .order_by(PanelDecision.created_at.desc()).first())
        bias = (db.query(BiasCheck).filter(BiasCheck.decision_id == panel.decision_id).order_by(BiasCheck.created_at.desc()).first()
                if panel else None)
        screening = (db.query(ScreeningResult).filter(ScreeningResult.candidate_id == cand.candidate_id)
                     .order_by(ScreeningResult.created_at.desc()).first())
        final = (db.query(HumanReview).filter(HumanReview.candidate_id == cand.candidate_id, HumanReview.is_final.isnot(False),
                                              HumanReview.decision.in_(["APPROVE", "REJECT"]))
                 .order_by(HumanReview.timestamp.desc()).first())
        rank_score = panel.merged_score if panel else (screening.score if screening else None)
        columns[STEP_OF.get(cand.current_stage, 0)]["applicants"].append({
            "candidate_id": cand.candidate_id, "name": cand.name, "current_stage": cand.current_stage, "source": cand.source,
            "rank_score": rank_score, "rank_basis": "panel" if panel else "screening" if screening else None,
            "screening_score": screening.score if screening else None,
            "missing_requirements": screening.missing_requirements if screening else [],
            "merged_score": panel.merged_score if panel else None, "recommendation": panel.recommendation if panel else None,
            "requires_two_reviewers": bool(panel and panel.requires_four_eyes_review),
            "bias_flag_status": bias.flag_status if bias else None, "decision": final.decision if final else None,
            "days_in_stage": (now - (cand.updated_at or cand.created_at)).days if (cand.updated_at or cand.created_at) else None,
        })
    for column in columns:
        column["applicants"].sort(key=lambda a: (a["rank_score"] is None, -(a["rank_score"] or 0), a["name"]))
        column["count"] = len(column["applicants"])
    return {"jd_id": jd.jd_id, "title": jd.title, "total": len(candidates), "columns": columns,
            "ranking_note": "Applicants are ordered by the panel's merged score, or by resume screening score before the panel has run. "
                            "Scores route attention; a person makes every decision."}
