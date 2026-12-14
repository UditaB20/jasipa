"""Transparent application status for candidates and the ranked per-job pipeline for recruiters."""
import json

from conftest import login, register_candidate
from helpers import STRONG_RESUME, make_pdf


def portal_applicant(client, jd_id, name="Status Applicant"):
    headers, _ = register_candidate(client, name)
    client.post("/api/candidate/upload-resume", headers=headers, files={"file": ("cv.pdf", make_pdf(STRONG_RESUME), "application/pdf")})
    app_id = client.post("/api/candidate/apply", headers=headers, json={"jd_id": jd_id}).json()["application_id"]
    return headers, app_id


def test_candidate_sees_each_step_with_time_and_next_step(client, software_job):
    """Feature: Transparent pipeline – candidate status after applying
    Input: candidate applies (auto-screened)
    Expected: Application received and Resume reviewed completed with timestamps; Assessments current; next step names them;
    events newest first; no scores anywhere in the payload"""
    headers, app_id = portal_applicant(client, software_job["jd_id"])
    status = client.get(f"/api/candidate/applications/{app_id}/status", headers=headers).json()
    steps = {s["key"]: s for s in status["steps"]}
    assert steps["APPLIED"]["status"] == "COMPLETED" and steps["APPLIED"]["reached_at"]
    assert steps["RESUME_SCREENED"]["status"] == "CURRENT" and steps["RESUME_SCREENED"]["reached_at"]
    assert steps["DECIDED"]["status"] == "UPCOMING" and steps["DECIDED"]["reached_at"] is None
    assert "assessments" in status["next_step"].lower()
    assert [e["stage"] for e in status["events"]][:2] == ["RESUME_SCREENED", "APPLIED"]
    assert status["company_name"] == "JASIPA Labs" and status["days_since_update"] == 0
    text = json.dumps(status).lower()
    assert "score" not in text and "merged" not in text and "cohort" not in text


def test_decision_outcome_message_and_feedback_reach_the_candidate(client, hr_headers, evaluated_candidate, db):
    """Feature: Transparent pipeline – decision
    Input: evaluated applicant; HR rejects with an internal note and a message to the candidate
    Expected: candidate sees Not moving forward, the team's message, resume-evidence feedback and all four assurances met;
    the internal reviewer note is not shown"""
    app_id = evaluated_candidate("strong", "Outcome Candidate")
    from app.database.models import Candidate
    cand = db.query(Candidate).filter(Candidate.candidate_id == app_id).first()
    headers = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"email": cand.email, "password": "s3cure-pass!"}).json()["access_token"]}
    before = client.get(f"/api/candidate/applications/{app_id}/status", headers=headers).json()
    assert before["status"]["title"] == "With the hiring team"
    assert {a["key"]: a["done"] for a in before["assurances"]} == {"same_assessment": True, "fairness_check": True,
                                                                   "human_decision": False, "audit_trail": True}
    status = client.get(f"/api/reviews/candidate/{app_id}", headers=hr_headers).json()
    response = client.post("/api/reviews/decide", headers=hr_headers, json={
        "candidate_id": app_id, "decision": "REJECT", "decision_id": status["decision_id"],
        "notes": "INTERNAL: compared with two stronger finalists.", "candidate_message": "Thank you, we hired for a more senior profile."})
    if response.json()["outcome"] != "FINAL":  # escalated: a second reviewer must agree
        reviewer = login(client, "reviewer@jasipa.ai", "reviewer123")
        client.post("/api/reviews/decide", headers=reviewer, json={"candidate_id": app_id, "decision": "REJECT", "decision_id": status["decision_id"],
                    "notes": "Agree with the first reviewer.", "candidate_message": "Thank you, we hired for a more senior profile."})
    after = client.get(f"/api/candidate/applications/{app_id}/status", headers=headers).json()
    assert after["status"]["outcome"] == "NOT_SELECTED" and "more senior profile" in after["status"]["message"]
    assert all(s["status"] == "COMPLETED" for s in after["steps"])
    assert after["feedback"]["strengths"] and "Python" in after["feedback"]["strengths"][0]
    assert all(a["done"] for a in after["assurances"])
    assert "INTERNAL" not in json.dumps(after)


def test_candidates_cannot_read_other_applications_status(client, software_job):
    """Feature: Transparent pipeline – isolation (negative)
    Input: candidate B requests candidate A's application status
    Expected: 404"""
    _, app_a = portal_applicant(client, software_job["jd_id"], "Applicant A")
    headers_b, _ = portal_applicant(client, software_job["jd_id"], "Applicant B")
    assert client.get(f"/api/candidate/applications/{app_a}/status", headers=headers_b).status_code == 404


def test_recruiter_pipeline_is_ranked_and_scoped(client, hr_headers, software_job, evaluated_candidate):
    """Feature: Recruiter pipeline – pre-ranked board
    Input: a strong and a weak evaluated applicant on the same job; recruiter not on the team; other company
    Expected: columns per step; each column sorted by rank score with bias status on panel-evaluated applicants;
    recruiter sees an empty board; other company 404"""
    strong = evaluated_candidate("strong", "Ranked Strong")
    weak = evaluated_candidate("weak", "Ranked Weak")
    board = client.get(f"/api/jobs/{software_job['jd_id']}/pipeline", headers=hr_headers).json()
    assert [c["key"] for c in board["columns"]] == ["APPLIED", "RESUME_SCREENED", "ASSESSMENTS", "EVALUATED", "HUMAN_REVIEW", "DECIDED"]
    review = next(c for c in board["columns"] if c["key"] == "HUMAN_REVIEW")["applicants"]
    ids = [a["candidate_id"] for a in review]
    assert strong in ids and weak in ids and ids.index(strong) < ids.index(weak)
    for column in board["columns"]:
        scores = [a["rank_score"] for a in column["applicants"] if a["rank_score"] is not None]
        assert scores == sorted(scores, reverse=True)
    assert all(a["bias_flag_status"] for a in review if a["rank_basis"] == "panel")
    recruiter = login(client, "recruiter@jasipa.ai", "admin123")
    assert client.get(f"/api/jobs/{software_job['jd_id']}/pipeline", headers=recruiter).json()["total"] == 0
    northwind = login(client, "admin@northwind.example", "northwind123")
    assert client.get(f"/api/jobs/{software_job['jd_id']}/pipeline", headers=northwind).status_code == 404
