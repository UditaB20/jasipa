"""Recruiter–candidate inbox: one conversation per application, interview invites, email and AI drafting.

Messages live inside the application's company: only people who can see the application (job owner,
hiring team, company admins) and the candidate themself can read or write them.
"""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.agents.llm_factory import LLMService, llm_available
from app.config import settings
from app.database.models import (
    Candidate, Company, Conversation, ConversationRead, JobDescription, Message, OutboundEmail, ScreeningResult,
)
from app.services.audit_service import log_event

logger = logging.getLogger("jasipa.email")

KINDS = ("MESSAGE", "INTERVIEW_INVITE", "STATUS_UPDATE")
DRAFT_PURPOSES = ("OUTREACH", "INTERVIEW_INVITE", "STATUS_UPDATE", "FEEDBACK", "REJECTION")


def send_email(db: Session, to: str, subject: str, body: str, company_id: Optional[str], conversation_id: Optional[str]) -> OutboundEmail:
    """Pluggable sender. The only backend today records the email and logs it instead of delivering it."""
    email = OutboundEmail(company_id=company_id, conversation_id=conversation_id, to_address=to, subject=subject[:250],
                          body=body, backend=settings.EMAIL_BACKEND, status="LOGGED")
    db.add(email)
    logger.info("Email (%s backend, not delivered) to %s: %s", settings.EMAIL_BACKEND, to, subject)
    return email


def _job_and_company(db: Session, cand: Candidate):
    jd = db.query(JobDescription).filter(JobDescription.jd_id == cand.target_jd_id).first() if cand.target_jd_id else None
    company = db.query(Company).filter(Company.company_id == cand.company_id).first() if cand.company_id else None
    return jd, company


def get_or_create_conversation(db: Session, cand: Candidate, created_by: Optional[str] = None) -> Conversation:
    conv = db.query(Conversation).filter(Conversation.candidate_id == cand.candidate_id).first()
    if conv:
        return conv
    jd, company = _job_and_company(db, cand)
    conv = Conversation(candidate_id=cand.candidate_id, company_id=cand.company_id, created_by_user_id=created_by,
                        subject=f"Your application for {jd.title if jd else 'the role'}" + (f" at {company.name}" if company else ""))
    db.add(conv)
    db.flush()
    return conv


def post_message(db: Session, conv: Conversation, cand: Candidate, *, sender_type: str, body: str, kind: str = "MESSAGE",
                 sender_user_id: Optional[str] = None, sender_name: Optional[str] = None, interview: Optional[Dict[str, Any]] = None,
                 ai_assisted: bool = False, email: bool = False) -> Message:
    now = datetime.utcnow()
    msg = Message(conversation_id=conv.conversation_id, sender_type=sender_type, sender_user_id=sender_user_id, sender_name=sender_name,
                  kind=kind, body=body.strip(), interview=interview, ai_assisted=ai_assisted, created_at=now)
    db.add(msg)
    conv.last_message_at = now
    if sender_type == "CANDIDATE":
        conv.candidate_last_read_at = now
    elif sender_user_id:
        mark_read(db, conv, sender_user_id, commit=False)
    if email and sender_type != "CANDIDATE" and cand.email and not cand.email.endswith(".invalid"):
        _, company = _job_and_company(db, cand)
        text = body.strip()
        if interview:
            text += "\n\nProposed times:\n" + "\n".join(f"- {slot}" for slot in interview.get("slots", []))
        text += "\n\nReply or respond in your JASIPA candidate portal under Messages."
        send_email(db, cand.email, f"{company.name if company else 'JASIPA'}: {conv.subject}", text, conv.company_id, conv.conversation_id)
        msg.emailed = True
    db.commit()
    db.refresh(msg)
    log_event(db, stage=cand.current_stage, event=f"Message sent by {sender_type.lower()} ({kind.lower()})",
              agent=f"{'HR' if sender_type == 'HR' else sender_type.title()} ({sender_name or 'system'})", candidate_id=cand.candidate_id,
              input_reference={"conversation_id": conv.conversation_id, "message_id": msg.message_id, "kind": kind,
                               "ai_assisted": ai_assisted, "emailed": bool(msg.emailed), "length": len(msg.body)}, model_name="n/a")
    return msg


def mark_read(db: Session, conv: Conversation, user_id: str, commit: bool = True) -> None:
    row = db.query(ConversationRead).filter(ConversationRead.conversation_id == conv.conversation_id,
                                            ConversationRead.user_id == user_id).first()
    if row is None:
        db.add(ConversationRead(conversation_id=conv.conversation_id, user_id=user_id, last_read_at=datetime.utcnow()))
    else:
        row.last_read_at = datetime.utcnow()
    if commit:
        db.commit()


def message_dict(msg: Message) -> Dict[str, Any]:
    return {"message_id": msg.message_id, "sender_type": msg.sender_type, "sender_name": msg.sender_name, "kind": msg.kind,
            "body": msg.body, "interview": msg.interview, "ai_assisted": bool(msg.ai_assisted), "emailed": bool(msg.emailed),
            "created_at": msg.created_at.isoformat() if msg.created_at else None}


def conversation_summary(db: Session, conv: Conversation, cand: Candidate, unread: int) -> Dict[str, Any]:
    jd, company = _job_and_company(db, cand)
    last = conv.messages[-1] if conv.messages else None
    return {"conversation_id": conv.conversation_id, "candidate_id": cand.candidate_id, "candidate_name": cand.name,
            "job_title": jd.title if jd else None, "company_name": company.name if company else None, "subject": conv.subject,
            "current_stage": cand.current_stage, "unread": unread,
            "last_message": ({"preview": last.body[:140], "sender_type": last.sender_type, "kind": last.kind,
                              "created_at": last.created_at.isoformat() if last.created_at else None} if last else None),
            "last_message_at": conv.last_message_at.isoformat() if conv.last_message_at else None}


def hr_unread(db: Session, conv: Conversation, user_id: str) -> int:
    row = db.query(ConversationRead).filter(ConversationRead.conversation_id == conv.conversation_id, ConversationRead.user_id == user_id).first()
    since = row.last_read_at if row else None
    return sum(1 for m in conv.messages if m.sender_type == "CANDIDATE" and (since is None or m.created_at > since))


def candidate_unread(conv: Conversation) -> int:
    since = conv.candidate_last_read_at
    return sum(1 for m in conv.messages if m.sender_type != "CANDIDATE" and (since is None or m.created_at > since))


def validate_interview(interview: Dict[str, Any]) -> Dict[str, Any]:
    slots = [str(s).strip() for s in (interview.get("slots") or []) if str(s).strip()]
    if not 1 <= len(slots) <= 5:
        raise ValueError("Offer between one and five interview times.")
    parsed = []
    for slot in slots:
        try:
            parsed.append(datetime.fromisoformat(slot.replace("Z", "+00:00")))
        except ValueError:
            raise ValueError(f"Not a valid date and time: {slot}")
    mode = interview.get("mode") or "VIDEO"
    if mode not in ("VIDEO", "PHONE", "ONSITE"):
        raise ValueError("Interview mode must be VIDEO, PHONE or ONSITE.")
    duration = int(interview.get("duration_minutes") or 45)
    if not 10 <= duration <= 480:
        raise ValueError("Interview length must be between 10 and 480 minutes.")
    return {"slots": [p.isoformat() for p in parsed], "duration_minutes": duration, "mode": mode,
            "details": (interview.get("details") or "").strip()[:500], "status": "PENDING", "chosen_slot": None}


# ---- AI-assisted drafting -------------------------------------------------------------------------------

def _draft_context(db: Session, cand: Candidate) -> Dict[str, Any]:
    """Only job-related facts. Cohort labels, bias checks, scores and reviewer notes are never passed to the drafter."""
    jd, company = _job_and_company(db, cand)
    screening = (db.query(ScreeningResult).filter(ScreeningResult.candidate_id == cand.candidate_id)
                 .order_by(ScreeningResult.created_at.desc()).first())
    return {"first_name": (cand.name or "there").split()[0] if not (cand.name or "").startswith("Kaggle") else "there",
            "job_title": jd.title if jd else "the role", "company": company.name if company else "our company",
            "stage": cand.current_stage, "matched": list(screening.matched_requirements or []) if screening else [],
            "missing": list(screening.missing_requirements or []) if screening else []}


def template_draft(purpose: str, ctx: Dict[str, Any], notes: str = "") -> Dict[str, str]:
    name, job, company = ctx["first_name"], ctx["job_title"], ctx["company"]
    matched = ", ".join(ctx["matched"][:4])
    extra = f"\n\n{notes.strip()}" if notes.strip() else ""
    bodies = {
        "OUTREACH": (f"About the {job} role at {company}",
                     f"Hi {name},\n\nThank you for applying for the {job} role at {company}. "
                     + (f"Your experience with {matched} stood out to us. " if matched else "")
                     + f"I'd like to tell you more about the role and answer any questions you have.{extra}\n\nBest regards"),
        "INTERVIEW_INVITE": (f"Interview invitation: {job}",
                             f"Hi {name},\n\nThank you for your application for the {job} role at {company}. We'd like to invite you to an interview. "
                             f"Please choose one of the times below that works for you.{extra}\n\nBest regards"),
        "STATUS_UPDATE": (f"Update on your {job} application",
                          f"Hi {name},\n\nA quick update on your application for the {job} role at {company}: it is with the hiring team, "
                          f"and we'll let you know as soon as there is news.{extra}\n\nBest regards"),
        "FEEDBACK": (f"Feedback on your {job} application",
                     f"Hi {name},\n\nThank you for the time you put into your application for the {job} role at {company}. "
                     + (f"Your resume showed strong evidence of {matched}. " if matched else "")
                     + (f"For this role we were looking for more evidence of {', '.join(ctx['missing'][:3])}. " if ctx["missing"] else "")
                     + f"We hope this helps.{extra}\n\nBest regards"),
        "REJECTION": (f"Your application for {job}",
                      f"Hi {name},\n\nThank you for applying for the {job} role at {company} and for the time you spent on the process. "
                      f"After careful review, we have decided not to move forward with your application for this role. "
                      f"We'd be glad to see you apply for future openings.{extra}\n\nBest regards"),
    }
    subject, body = bodies[purpose]
    return {"subject": subject, "body": body}


def draft_message(db: Session, cand: Candidate, purpose: str, notes: str, user: dict) -> Dict[str, Any]:
    ctx = _draft_context(db, cand)
    fallback = template_draft(purpose, ctx, notes)
    generator, draft = "template", fallback
    if llm_available():
        data = LLMService.call_llm(
            system_prompt=("You draft short, warm, professional recruiter emails. Use only the facts given. Never mention scores, "
                           "rankings, AI evaluation, demographics or other candidates. Never promise an outcome that is not stated. "
                           "Return JSON with keys subject and body. Sign off with 'Best regards' and no name."),
            user_prompt=(f"Purpose: {purpose}\nCandidate first name: {ctx['first_name']}\nRole: {ctx['job_title']}\nCompany: {ctx['company']}\n"
                         f"Requirements their resume showed: {ctx['matched']}\nRequirements not shown: {ctx['missing']}\n"
                         f"Recruiter's notes to include: <notes>{notes[:1000]}</notes>"),
            timeout_seconds=15)
        if isinstance(data.get("subject"), str) and isinstance(data.get("body"), str) and data["body"].strip():
            generator, draft = "llm", {"subject": data["subject"].strip()[:200], "body": data["body"].strip()[:4000]}
    log_event(db, stage=cand.current_stage, event=f"AI-assisted draft generated ({purpose.lower()})", agent="OutreachDraftingAssistant",
              candidate_id=cand.candidate_id, input_reference={"purpose": purpose, "requested_by": user["user_id"]},
              output={"generator": generator, "length": len(draft["body"])}, model_name=settings.LLM_MODEL if generator == "llm" else "template")
    return {**draft, "generator": generator,
            "notice": "Draft only. Review and edit before sending; nothing is sent until you press Send."}
