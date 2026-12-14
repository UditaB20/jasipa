"""Recruiter–candidate inbox: messaging, interview invites, logged email, AI drafts and isolation."""
from datetime import datetime, timedelta

from conftest import login, register_candidate
from helpers import STRONG_RESUME, make_pdf


def applicant(client, jd_id, name="Inbox Applicant"):
    headers, _ = register_candidate(client, name)
    client.post("/api/candidate/upload-resume", headers=headers, files={"file": ("cv.pdf", make_pdf(STRONG_RESUME), "application/pdf")})
    app_id = client.post("/api/candidate/apply", headers=headers, json={"jd_id": jd_id}).json()["application_id"]
    return headers, app_id


def test_recruiter_messages_candidate_who_replies(client, hr_headers, software_job, db):
    """Feature: Inbox – two-way messaging with logged email
    Input: HR messages an applicant (email on); candidate lists, reads and replies
    Expected: one conversation about the role; candidate unread 1 then 0; HR unread 1 after the reply; email recorded, not delivered"""
    headers, app_id = applicant(client, software_job["jd_id"])
    sent = client.post("/api/inbox/messages", headers=hr_headers, json={"candidate_id": app_id, "body": "Hi! Are you free to chat this week?"})
    assert sent.status_code == 201, sent.text
    conv_id = sent.json()["conversation_id"]
    assert sent.json()["message"]["emailed"] is True
    mine = client.get("/api/candidate/inbox/conversations", headers=headers).json()
    assert mine["unread_total"] == 1 and mine["conversations"][0]["subject"].startswith("Your application for Backend Engineer")
    thread = client.get(f"/api/candidate/inbox/conversations/{conv_id}", headers=headers).json()
    assert [m["body"] for m in thread["messages"]] == ["Hi! Are you free to chat this week?"]
    assert client.get("/api/candidate/inbox/conversations", headers=headers).json()["unread_total"] == 0
    assert client.post(f"/api/candidate/inbox/conversations/{conv_id}/messages", headers=headers, json={"body": "Yes, Thursday works."}).status_code == 201
    hr_view = client.get("/api/inbox/conversations", headers=hr_headers, params={"candidate_id": app_id}).json()
    assert hr_view["conversations"][0]["unread"] == 1
    client.get(f"/api/inbox/conversations/{conv_id}", headers=hr_headers)
    assert client.get("/api/inbox/conversations", headers=hr_headers, params={"candidate_id": app_id}).json()["conversations"][0]["unread"] == 0
    from app.database.models import OutboundEmail
    db.expire_all()
    emails = db.query(OutboundEmail).filter(OutboundEmail.conversation_id == conv_id).all()
    assert len(emails) == 1 and emails[0].status == "LOGGED" and emails[0].to_address.endswith("@example.org")


def test_interview_invite_accept_and_validation(client, hr_headers, software_job):
    """Feature: Inbox – interview invites
    Input: invite without times; invite with two times; candidate picks an unoffered time, then a valid one, then answers again
    Expected: 422; invite created PENDING; 422; ACCEPTED with the chosen time and a response message; second answer 409"""
    headers, app_id = applicant(client, software_job["jd_id"], "Invite Applicant")
    base = {"candidate_id": app_id, "kind": "INTERVIEW_INVITE", "body": "We'd love to interview you."}
    assert client.post("/api/inbox/messages", headers=hr_headers, json=base).status_code == 422
    slots = [(datetime.utcnow() + timedelta(days=d)).replace(microsecond=0).isoformat() for d in (2, 3)]
    sent = client.post("/api/inbox/messages", headers=hr_headers, json={**base, "interview": {"slots": slots, "mode": "VIDEO", "duration_minutes": 45}}).json()
    conv_id, invite = sent["conversation_id"], sent["message"]
    assert invite["interview"]["status"] == "PENDING" and invite["interview"]["slots"] == slots
    url = f"/api/candidate/inbox/conversations/{conv_id}/interview-response"
    assert client.post(url, headers=headers, json={"message_id": invite["message_id"], "accept": True, "slot": "2030-01-01T00:00:00"}).status_code == 422
    accepted = client.post(url, headers=headers, json={"message_id": invite["message_id"], "accept": True, "slot": slots[1]})
    assert accepted.status_code == 201 and accepted.json()["kind"] == "INTERVIEW_RESPONSE"
    thread = client.get(f"/api/inbox/conversations/{conv_id}", headers=hr_headers).json()["messages"]
    assert thread[0]["interview"]["status"] == "ACCEPTED" and thread[0]["interview"]["chosen_slot"] == slots[1]
    assert client.post(url, headers=headers, json={"message_id": invite["message_id"], "accept": False}).status_code == 409


def test_inbox_is_isolated_between_companies_team_and_candidates(client, hr_headers, software_job):
    """Feature: Inbox – isolation (negative)
    Input: Northwind admin, a recruiter not on the job's team, and another candidate try to read or write the conversation
    Expected: 404 for each; none of them list it"""
    headers, app_id = applicant(client, software_job["jd_id"], "Private Applicant")
    conv_id = client.post("/api/inbox/messages", headers=hr_headers, json={"candidate_id": app_id, "body": "Private note to you."}).json()["conversation_id"]
    for outsider in (login(client, "admin@northwind.example", "northwind123"), login(client, "recruiter@jasipa.ai", "admin123")):
        assert client.get(f"/api/inbox/conversations/{conv_id}", headers=outsider).status_code == 404
        assert client.post(f"/api/inbox/conversations/{conv_id}/messages", headers=outsider, json={"body": "hi"}).status_code == 404
        assert client.post("/api/inbox/messages", headers=outsider, json={"candidate_id": app_id, "body": "hi"}).status_code == 404
        assert conv_id not in [c["conversation_id"] for c in client.get("/api/inbox/conversations", headers=outsider).json()["conversations"]]
    other, _ = applicant(client, software_job["jd_id"], "Other Applicant")
    assert client.get(f"/api/candidate/inbox/conversations/{conv_id}", headers=other).status_code == 404
    assert client.post(f"/api/candidate/inbox/conversations/{conv_id}/messages", headers=other, json={"body": "hi"}).status_code == 404


def test_ai_draft_uses_job_facts_only_and_is_not_sent(client, hr_headers, software_job, db):
    """Feature: Inbox – AI-assisted drafting
    Input: HR asks for an interview-invite draft and a feedback draft (LLM disabled, so template)
    Expected: subject and body mention the role and first name; feedback cites resume evidence; no message is created; audit entry recorded"""
    headers, app_id = applicant(client, software_job["jd_id"], "Draft Applicant")
    draft = client.post("/api/inbox/draft", headers=hr_headers, json={"candidate_id": app_id, "purpose": "INTERVIEW_INVITE",
                                                                    "notes": "The interview is 45 minutes with the team lead."}).json()
    assert draft["generator"] == "template" and "Backend Engineer" in draft["subject"] and draft["body"].startswith("Hi Draft,")
    assert "45 minutes with the team lead" in draft["body"]
    feedback = client.post("/api/inbox/draft", headers=hr_headers, json={"candidate_id": app_id, "purpose": "FEEDBACK"}).json()
    assert "Python" in feedback["body"]
    for text in (draft["body"], feedback["body"]):
        assert "score" not in text.lower() and "cohort" not in text.lower()
    assert client.get("/api/inbox/conversations", headers=hr_headers, params={"candidate_id": app_id}).json()["conversations"] == []
    from app.database.models import AuditLog
    assert db.query(AuditLog).filter(AuditLog.candidate_id == app_id, AuditLog.agent == "OutreachDraftingAssistant").count() == 2
    northwind = login(client, "admin@northwind.example", "northwind123")
    assert client.post("/api/inbox/draft", headers=northwind, json={"candidate_id": app_id, "purpose": "OUTREACH"}).status_code == 404


def test_final_decision_posts_status_update_to_inbox(client, hr_headers, evaluated_candidate, db):
    """Feature: Inbox – automatic status updates
    Input: HR approves an evaluated applicant with a message to the candidate
    Expected: candidate's inbox has a STATUS_UPDATE with the outcome and message, emailed"""
    app_id = evaluated_candidate("strong", "Decision Inbox Candidate")
    from app.database.models import Candidate
    email = db.query(Candidate).filter(Candidate.candidate_id == app_id).first().email
    headers = login(client, email, "s3cure-pass!")
    status = client.get(f"/api/reviews/candidate/{app_id}", headers=hr_headers).json()
    body = {"candidate_id": app_id, "decision": "APPROVE", "decision_id": status["decision_id"], "notes": "Strong evidence across all stages.",
            "candidate_message": "We'll call you tomorrow."}
    if client.post("/api/reviews/decide", headers=hr_headers, json=body).json()["outcome"] != "FINAL":
        client.post("/api/reviews/decide", headers=login(client, "reviewer@jasipa.ai", "reviewer123"), json={**body, "notes": "Agree, strong evidence."})
    convs = client.get("/api/candidate/inbox/conversations", headers=headers).json()["conversations"]
    thread = client.get(f"/api/candidate/inbox/conversations/{convs[0]['conversation_id']}", headers=headers).json()["messages"]
    update = thread[-1]
    assert update["kind"] == "STATUS_UPDATE" and "moving forward" in update["body"] and "call you tomorrow" in update["body"]
    assert update["emailed"] is True and update["sender_type"] == "SYSTEM"
