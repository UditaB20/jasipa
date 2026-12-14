"""Unified inbox: recruiters message candidates about a specific application; candidates reply and answer invites."""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.security import require_candidate, require_hr
from app.database.models import Candidate, Conversation, Message
from app.database.session import get_db
from app.services.access import get_candidate, visible_candidates
from app.services.inbox import (
    DRAFT_PURPOSES, candidate_unread, conversation_summary, draft_message, get_or_create_conversation, hr_unread, mark_read,
    message_dict, post_message, validate_interview,
)

router = APIRouter(prefix="/inbox", tags=["Recruiter Inbox"])
candidate_router = APIRouter(prefix="/candidate/inbox", tags=["Candidate Inbox"])


class InterviewSpec(BaseModel):
    slots: List[str] = Field(min_length=1, max_length=5)
    duration_minutes: int = 45
    mode: Literal["VIDEO", "PHONE", "ONSITE"] = "VIDEO"
    details: Optional[str] = Field(None, max_length=500)


class HRMessageCreate(BaseModel):
    candidate_id: Optional[str] = None  # Required when starting a conversation
    kind: Literal["MESSAGE", "INTERVIEW_INVITE", "STATUS_UPDATE"] = "MESSAGE"
    body: str = Field(min_length=1, max_length=8000)
    interview: Optional[InterviewSpec] = None
    send_email: bool = True
    ai_assisted: bool = False


class DraftRequest(BaseModel):
    candidate_id: str
    purpose: Literal["OUTREACH", "INTERVIEW_INVITE", "STATUS_UPDATE", "FEEDBACK", "REJECTION"]
    notes: str = Field("", max_length=1000)


class CandidateReply(BaseModel):
    body: str = Field(min_length=1, max_length=8000)


class InterviewResponse(BaseModel):
    message_id: str
    accept: bool
    slot: Optional[str] = None
    note: Optional[str] = Field(None, max_length=1000)


def _hr_conversation(db: Session, user: dict, conversation_id: str):
    conv = db.query(Conversation).filter(Conversation.conversation_id == conversation_id,
                                         Conversation.company_id == user["company_id"]).first()
    cand = get_candidate(db, user, conv.candidate_id, detail="Conversation not found") if conv else None
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv, cand


def _send(db: Session, user: dict, conv: Conversation, cand: Candidate, payload: HRMessageCreate) -> Dict[str, Any]:
    interview = None
    if payload.kind == "INTERVIEW_INVITE":
        if not payload.interview:
            raise HTTPException(status_code=422, detail="An interview invite needs at least one proposed time.")
        try:
            interview = validate_interview(payload.interview.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    msg = post_message(db, conv, cand, sender_type="HR", body=payload.body, kind=payload.kind, sender_user_id=user["user_id"],
                       sender_name=user["name"], interview=interview, ai_assisted=payload.ai_assisted, email=payload.send_email)
    return message_dict(msg)


@router.get("/conversations")
def list_conversations(candidate_id: Optional[str] = None, user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Conversations about applications this user can see, newest activity first, with per-user unread counts."""
    visible = {c.candidate_id: c for c in visible_candidates(db, user).all()}
    query = db.query(Conversation).filter(Conversation.company_id == user["company_id"])
    if candidate_id:
        query = query.filter(Conversation.candidate_id == candidate_id)
    rows = [conv for conv in query.order_by(Conversation.last_message_at.desc()).all() if conv.candidate_id in visible]
    items = [conversation_summary(db, conv, visible[conv.candidate_id], hr_unread(db, conv, user["user_id"])) for conv in rows]
    return {"conversations": items, "unread_total": sum(i["unread"] for i in items)}


@router.get("/unread-count")
def unread_count(user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    return {"unread": list_conversations(None, user, db)["unread_total"]}


@router.post("/messages", status_code=201)
def start_or_send(payload: HRMessageCreate, user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """Messages a candidate about their application, starting the conversation if needed."""
    cand = get_candidate(db, user, payload.candidate_id)
    if not cand.target_jd_id:
        raise HTTPException(status_code=409, detail="Messages are about a specific application; this record has no job.")
    conv = get_or_create_conversation(db, cand, created_by=user["user_id"])
    return {"conversation_id": conv.conversation_id, "message": _send(db, user, conv, cand, payload)}


@router.get("/conversations/{conversation_id}")
def read_conversation(conversation_id: str, user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    conv, cand = _hr_conversation(db, user, conversation_id)
    summary = conversation_summary(db, conv, cand, 0)
    mark_read(db, conv, user["user_id"])
    return {**summary, "candidate_email": cand.email, "messages": [message_dict(m) for m in conv.messages]}


@router.post("/conversations/{conversation_id}/messages", status_code=201)
def reply(conversation_id: str, payload: HRMessageCreate, user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    conv, cand = _hr_conversation(db, user, conversation_id)
    return _send(db, user, conv, cand, payload)


@router.post("/draft")
def ai_draft(payload: DraftRequest, user: dict = Depends(require_hr), db: Session = Depends(get_db)):
    """AI-assisted draft (template fallback). Never sent automatically; uses no scores, cohort or bias data."""
    cand = get_candidate(db, user, payload.candidate_id)
    return draft_message(db, cand, payload.purpose, payload.notes, user)


# ---- Candidate side ------------------------------------------------------------------------------------

def _my_conversations(db: Session, auth_user: dict):
    from app.api.candidate_portal import _applications, _me
    apps = {a.candidate_id: a for a in _applications(db, _me(db, auth_user))}
    convs = db.query(Conversation).filter(Conversation.candidate_id.in_(list(apps))).order_by(Conversation.last_message_at.desc()).all() if apps else []
    return apps, convs


def _my_conversation(db: Session, auth_user: dict, conversation_id: str):
    apps, convs = _my_conversations(db, auth_user)
    conv = next((c for c in convs if c.conversation_id == conversation_id), None)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv, apps[conv.candidate_id]


@candidate_router.get("/conversations")
def my_conversations(auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    apps, convs = _my_conversations(db, auth_user)
    items = [conversation_summary(db, c, apps[c.candidate_id], candidate_unread(c)) for c in convs]
    return {"conversations": items, "unread_total": sum(i["unread"] for i in items)}


@candidate_router.get("/conversations/{conversation_id}")
def my_conversation(conversation_id: str, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    conv, cand = _my_conversation(db, auth_user, conversation_id)
    summary = conversation_summary(db, conv, cand, 0)
    conv.candidate_last_read_at = datetime.utcnow()
    db.commit()
    return {**summary, "messages": [message_dict(m) for m in conv.messages]}


@candidate_router.post("/conversations/{conversation_id}/messages", status_code=201)
def my_reply(conversation_id: str, payload: CandidateReply, auth_user: dict = Depends(require_candidate), db: Session = Depends(get_db)):
    conv, cand = _my_conversation(db, auth_user, conversation_id)
    return message_dict(post_message(db, conv, cand, sender_type="CANDIDATE", body=payload.body, sender_name=cand.name))


@candidate_router.post("/conversations/{conversation_id}/interview-response", status_code=201)
def respond_to_invite(conversation_id: str, payload: InterviewResponse, auth_user: dict = Depends(require_candidate),
                      db: Session = Depends(get_db)):
    """Accept one proposed time or decline; the recruiter sees the answer in the conversation."""
    conv, cand = _my_conversation(db, auth_user, conversation_id)
    invite = db.query(Message).filter(Message.message_id == payload.message_id, Message.conversation_id == conv.conversation_id,
                                      Message.kind == "INTERVIEW_INVITE").first()
    if not invite:
        raise HTTPException(status_code=404, detail="Interview invite not found")
    details = dict(invite.interview or {})
    if details.get("status") != "PENDING":
        raise HTTPException(status_code=409, detail="You have already answered this invite.")
    if payload.accept:
        if payload.slot not in details.get("slots", []):
            raise HTTPException(status_code=422, detail="Choose one of the proposed times.")
        details.update(status="ACCEPTED", chosen_slot=payload.slot)
        body = "Accepted the interview time."
    else:
        details.update(status="DECLINED")
        body = "Declined the proposed interview times."
    if payload.note:
        body += f"\n\n{payload.note.strip()}"
    invite.interview = details
    db.commit()
    msg = post_message(db, conv, cand, sender_type="CANDIDATE", body=body, kind="INTERVIEW_RESPONSE", sender_name=cand.name,
                       interview={"in_reply_to": invite.message_id, "status": details["status"], "chosen_slot": details.get("chosen_slot")})
    return message_dict(msg)
