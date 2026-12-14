"""Company workspaces: strict routing of applications to the owning company's hiring team."""
import uuid

import pytest

from conftest import login, register_candidate
from helpers import STRONG_RESUME, make_pdf


@pytest.fixture(scope="module")
def northwind_headers(client):
    return login(client, "admin@northwind.example", "northwind123")


@pytest.fixture(scope="module")
def recruiter_headers(client):
    return login(client, "recruiter@jasipa.ai", "admin123")


@pytest.fixture(scope="module")
def northwind_job(client, northwind_headers):
    jobs = client.get("/api/jobs/", headers=northwind_headers).json()
    assert len(jobs) == 1 and jobs[0]["title"] == "Data Analyst"
    return jobs[0]


def applicant(client, jd_id, name="Isolation Applicant"):
    headers, _ = register_candidate(client, name)
    assert client.post("/api/candidate/upload-resume", headers=headers,
                       files={"file": ("cv.pdf", make_pdf(STRONG_RESUME), "application/pdf")}).status_code == 200
    response = client.post("/api/candidate/apply", headers=headers, json={"jd_id": jd_id})
    assert response.status_code == 200, response.text
    return headers, response.json()["application_id"]


def test_application_is_routed_only_to_the_owning_company(client, hr_headers, northwind_headers, northwind_job):
    """Feature: Company isolation – application routing
    Input: a candidate applies to a Northwind job
    Expected: Northwind admin sees the application; JASIPA Labs HR gets 404 on every route that names it"""
    _, app_id = applicant(client, northwind_job["jd_id"])
    assert app_id in [c["candidate_id"] for c in client.get("/api/candidates/", headers=northwind_headers).json()]
    assert client.get(f"/api/candidates/{app_id}", headers=northwind_headers).status_code == 200

    assert app_id not in [c["candidate_id"] for c in client.get("/api/candidates/", headers=hr_headers).json()]
    for method, route, body in [
        ("GET", f"/api/candidates/{app_id}", None), ("PATCH", f"/api/candidates/{app_id}", {"phone": "1"}),
        ("GET", f"/api/candidates/{app_id}/resume", None), ("GET", f"/api/assessments/candidate/{app_id}", None),
        ("GET", f"/api/audit/candidate/{app_id}", None), ("GET", f"/api/reviews/candidate/{app_id}", None),
        ("POST", "/api/reviews/decide", {"candidate_id": app_id, "decision": "REJECT", "notes": "Cross-company attempt."}),
        ("POST", "/api/pipeline/run-full-graph", {"candidate_id": app_id}),
        ("POST", "/api/mcp/execute", {"name": "get_candidate", "arguments": {"candidate_id": app_id}}),
    ]:
        assert client.request(method, route, headers=hr_headers, json=body).status_code == 404, route
    logs = client.get(f"/api/audit/logs?limit=1000", headers=hr_headers).json()
    assert all(entry["candidate_id"] != app_id for entry in logs)


def test_jobs_rubrics_and_questions_are_company_scoped(client, hr_headers, northwind_headers, northwind_job):
    """Feature: Company isolation – jobs
    Input: each company lists jobs and requests the other's job, rubric and questions
    Expected: disjoint job lists; 404 for the other company's job resources"""
    mine = {j["jd_id"] for j in client.get("/api/jobs/", headers=hr_headers).json()}
    theirs = {j["jd_id"] for j in client.get("/api/jobs/", headers=northwind_headers).json()}
    assert mine and theirs and not (mine & theirs)
    for route in (f"/api/jobs/{northwind_job['jd_id']}", f"/api/jobs/{northwind_job['jd_id']}/rubric",
                  f"/api/assessments/questions/{northwind_job['jd_id']}", f"/api/jobs/{northwind_job['jd_id']}/team"):
        assert client.get(route, headers=hr_headers).status_code == 404, route
    assert client.get("/api/jobs/JD-KAG-HR", headers=northwind_headers).status_code == 404
    assert client.put("/api/jobs/JD-KAG-HR/rubric", headers=northwind_headers, json={"resume_weight": 0.4}).status_code == 404


def test_dashboard_bias_and_audit_only_cover_own_company(client, hr_headers, northwind_headers, northwind_job):
    """Feature: Company isolation – aggregates
    Input: dashboard, bias analytics and audit verification for both companies
    Expected: Northwind's totals count only its own applications and audit entries; the shared chain still verifies"""
    applicant(client, northwind_job["jd_id"], "Aggregate Applicant")
    theirs = client.get("/api/dashboard/summary", headers=northwind_headers).json()
    mine = client.get("/api/dashboard/summary", headers=hr_headers).json()
    assert theirs["company_name"] == "Northwind Analytics" and mine["company_name"] == "JASIPA Labs"
    assert theirs["total_candidates"] == len(client.get("/api/candidates/", headers=northwind_headers).json())
    assert theirs["total_candidates"] < mine["total_candidates"]
    their_verify = client.get("/api/audit/verify", headers=northwind_headers).json()
    my_verify = client.get("/api/audit/verify", headers=hr_headers).json()
    assert their_verify["verified"] and my_verify["verified"]
    assert 0 < their_verify["total_audited"] < my_verify["total_audited"]
    company_id = client.get("/api/company/", headers=northwind_headers).json()["company_id"]
    from app.database.session import SessionLocal
    from app.database.models import AuditLog
    with SessionLocal() as db:
        assert their_verify["total_audited"] == db.query(AuditLog).filter(AuditLog.company_id == company_id).count()
    analytics = client.get("/api/bias/analytics", headers=northwind_headers).json()
    assert analytics["bias_checks_recorded"] == 0


def test_hiring_team_controls_visibility_inside_a_company(client, hr_headers, recruiter_headers, software_job):
    """Feature: Strict routing – owner, hiring team and admins
    Input: application to a job owned by the HR admin whose team is only the reviewer; recruiter then added to the team
    Expected: recruiter gets 404 and cannot edit the rubric (403) before; sees the application after being added"""
    _, app_id = applicant(client, software_job["jd_id"], "Team Routing Applicant")
    assert client.get(f"/api/candidates/{app_id}", headers=recruiter_headers).status_code == 404
    assert app_id not in [c["candidate_id"] for c in client.get("/api/candidates/", headers=recruiter_headers).json()]
    assert client.put(f"/api/jobs/{software_job['jd_id']}/rubric", headers=recruiter_headers,
                      json={"resume_weight": 0.4, "skill_weight": 0.4, "culture_weight": 0.2}).status_code == 403
    assert client.put(f"/api/jobs/{software_job['jd_id']}/team", headers=recruiter_headers, json={"user_ids": []}).status_code == 403

    team = client.get(f"/api/jobs/{software_job['jd_id']}/team", headers=hr_headers).json()
    members = client.get("/api/company/", headers=hr_headers).json()["members"]
    recruiter_id = next(m["user_id"] for m in members if m["email"] == "recruiter@jasipa.ai")
    ids = [m["user_id"] for m in team["team"]] + [recruiter_id]
    try:
        assert client.put(f"/api/jobs/{software_job['jd_id']}/team", headers=hr_headers, json={"user_ids": ids}).status_code == 200
        assert client.get(f"/api/candidates/{app_id}", headers=recruiter_headers).status_code == 200
    finally:
        client.put(f"/api/jobs/{software_job['jd_id']}/team", headers=hr_headers, json={"user_ids": [m["user_id"] for m in team["team"]]})
    assert client.get(f"/api/candidates/{app_id}", headers=recruiter_headers).status_code == 404


def test_team_members_must_belong_to_the_company(client, hr_headers, northwind_headers, software_job):
    """Feature: Strict routing – team validation (negative)
    Input: JASIPA Labs admin adds a Northwind user to a job team
    Expected: 422; team unchanged"""
    outsider = client.get("/api/company/", headers=northwind_headers).json()["members"][0]["user_id"]
    before = client.get(f"/api/jobs/{software_job['jd_id']}/team", headers=hr_headers).json()["team"]
    response = client.put(f"/api/jobs/{software_job['jd_id']}/team", headers=hr_headers, json={"user_ids": [outsider]})
    assert response.status_code == 422
    assert client.get(f"/api/jobs/{software_job['jd_id']}/team", headers=hr_headers).json()["team"] == before


def test_company_registration_creates_an_empty_isolated_workspace(client):
    """Feature: Company workspaces – sign-up
    Input: register a new company; duplicate admin email
    Expected: 201 with HR session; no jobs or candidates visible; one admin member; duplicate 409"""
    email = f"founder-{uuid.uuid4().hex[:8]}@acme.example"
    response = client.post("/api/auth/register-company", json={"company_name": "Acme Robotics", "name": "Ada Founder",
                                                               "email": email, "password": "acme-pass-123"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user"]["company_name"] == "Acme Robotics" and body["user"]["company_role"] == "COMPANY_ADMIN"
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get("/api/jobs/", headers=headers).json() == []
    assert client.get("/api/candidates/", headers=headers).json() == []
    assert [m["email"] for m in client.get("/api/company/", headers=headers).json()["members"]] == [email]
    assert client.post("/api/auth/register-company", json={"company_name": "Other", "name": "Ada Again", "email": email,
                                                          "password": "acme-pass-123"}).status_code == 409


def test_member_management_is_admin_only(client, recruiter_headers):
    """Feature: Company workspaces – members
    Input: recruiter adds a member; admin adds a reviewer who signs in; admin tries to demote the only admin
    Expected: 403; 201 and the new member can sign in; 409"""
    email = f"member-{uuid.uuid4().hex[:8]}@acme.example"
    admin = client.post("/api/auth/register-company", json={"company_name": "Member Co", "name": "Mia Admin",
                                                            "email": email, "password": "member-pass-1"}).json()
    admin_headers = {"Authorization": f"Bearer {admin['access_token']}"}
    new = {"name": "Rae Reviewer", "email": f"rae-{uuid.uuid4().hex[:6]}@acme.example", "role": "REVIEWER", "password": "reviewer-pass"}
    assert client.post("/api/company/members", headers=recruiter_headers, json=new).status_code == 403
    assert client.post("/api/company/members", headers=admin_headers, json=new).status_code == 201
    assert login(client, new["email"], new["password"])
    response = client.patch(f"/api/company/members/{admin['user']['user_id']}", headers=admin_headers, json={"role": "RECRUITER"})
    assert response.status_code == 409


def test_closed_jobs_stop_new_applications(client, hr_headers):
    """Feature: Jobs – open/closed status
    Input: HR closes a job; candidate lists open roles and applies
    Expected: closed job not listed and apply returns 409; reopening lists it again"""
    job = client.post("/api/jobs/", headers=hr_headers, json={"title": "Closed Role", "department": "Ops",
        "description": "Coordinate warehouse operations across three regional sites.", "required_skills": ["Logistics"]}).json()
    assert client.patch(f"/api/jobs/{job['jd_id']}/status", headers=hr_headers, json={"status": "CLOSED"}).json()["status"] == "CLOSED"
    headers, _ = register_candidate(client, "Closed Job Applicant")
    client.post("/api/candidate/upload-resume", headers=headers, files={"file": ("cv.pdf", make_pdf(STRONG_RESUME), "application/pdf")})
    assert job["jd_id"] not in [j["jd_id"] for j in client.get("/api/candidate/jobs", headers=headers).json()]
    assert client.post("/api/candidate/apply", headers=headers, json={"jd_id": job["jd_id"]}).status_code == 409
    client.patch(f"/api/jobs/{job['jd_id']}/status", headers=hr_headers, json={"status": "OPEN"})
    listed = {j["jd_id"]: j for j in client.get("/api/candidate/jobs", headers=headers).json()}
    assert listed[job["jd_id"]]["company_name"] == "JASIPA Labs"


def test_global_settings_need_a_platform_admin(client, northwind_headers, hr_headers):
    """Feature: Company isolation – process-wide settings
    Input: Northwind admin and platform admin patch the panel coordinator config
    Expected: 403 for the company admin; 200 for the platform admin"""
    body = {"explanation_detail_level": "detailed"}
    assert client.patch("/api/admin/panel-coordinator-config", headers=northwind_headers, json=body).status_code == 403
    assert client.patch("/api/admin/panel-coordinator-config", headers=hr_headers, json=body).status_code == 200


def test_deactivated_member_loses_access_immediately(client):
    """Feature: Company workspaces – revocation
    Input: admin deactivates a recruiter who holds a valid token
    Expected: the recruiter's next request is 401"""
    admin = client.post("/api/auth/register-company", json={"company_name": "Revoke Co", "name": "Rob Admin",
                                                            "email": f"rob-{uuid.uuid4().hex[:6]}@revoke.example",
                                                            "password": "revoke-pass-1"}).json()
    admin_headers = {"Authorization": f"Bearer {admin['access_token']}"}
    new = {"name": "Tess Temp", "email": f"tess-{uuid.uuid4().hex[:6]}@revoke.example", "role": "RECRUITER", "password": "temp-pass-1"}
    member = client.post("/api/company/members", headers=admin_headers, json=new).json()
    headers = login(client, new["email"], new["password"])
    assert client.get("/api/jobs/", headers=headers).status_code == 200
    client.patch(f"/api/company/members/{member['user_id']}", headers=admin_headers, json={"is_active": False})
    assert client.get("/api/jobs/", headers=headers).status_code == 401
