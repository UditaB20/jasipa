"""Opportunities hub: discovery across companies, saved jobs and the explained Recommended Jobs feed."""
from conftest import register_candidate
from helpers import STRONG_RESUME, WEAK_RESUME, make_pdf


def candidate_with(client, resume=STRONG_RESUME, name="Opportunity Seeker"):
    headers, _ = register_candidate(client, name)
    assert client.post("/api/candidate/upload-resume", headers=headers,
                       files={"file": ("cv.pdf", make_pdf(resume), "application/pdf")}).status_code == 200
    return headers


def test_opportunities_list_open_jobs_from_every_company_with_fit(client, software_job):
    """Feature: Opportunities hub – discovery
    Input: candidate with a Python/SQL resume opens the hub
    Expected: jobs from both companies; each has a fit with band, strengths and gaps; facets list locations and companies"""
    headers = candidate_with(client)
    body = client.get("/api/candidate/opportunities", headers=headers).json()
    companies = {r["company_name"] for r in body["results"]}
    assert {"JASIPA Labs", "Northwind Analytics"} <= companies
    assert body["total"] == body["open_jobs"] == len(body["results"])
    backend = next(r for r in body["results"] if r["jd_id"] == software_job["jd_id"])
    assert backend["fit"]["band"] == "STRONG" and backend["fit"]["missing_skills"] == []
    assert any("Python" in s for s in backend["fit"]["strengths"])
    assert {c["name"] for c in body["facets"]["companies"]} >= {"JASIPA Labs", "Northwind Analytics"}
    assert "Mumbai" in body["facets"]["locations"]
    scores = [r["fit"]["score"] for r in body["results"]]
    assert scores == sorted(scores, reverse=True)


def test_opportunity_filters(client):
    """Feature: Opportunities hub – filters
    Input: keyword, location, work mode, company, skill and experience filters
    Expected: every result satisfies the filter; an unmatched keyword returns nothing"""
    headers = candidate_with(client)
    get = lambda **p: client.get("/api/candidate/opportunities", headers=headers, params=p).json()["results"]
    assert all(r["location"] == "Mumbai" for r in get(location="mumbai")) and get(location="Mumbai")
    assert all(r["work_mode"] == "REMOTE" for r in get(work_mode="REMOTE")) and get(work_mode="REMOTE")
    northwind = next(c["company_id"] for c in client.get("/api/candidate/opportunities", headers=headers).json()["facets"]["companies"]
                     if c["name"] == "Northwind Analytics")
    assert [r["title"] for r in get(company_id=northwind)] == ["Data Analyst"]
    assert all("SQL" in r["required_skills"] + r["preferred_skills"] for r in get(skill="sql"))
    assert all((r["min_experience"] or 0) <= 1 for r in get(max_experience=1))
    assert get(q="analyst dashboards")[0]["title"] == "Data Analyst"
    assert get(q="zzz-no-such-role") == []


def test_saved_jobs(client, software_job):
    """Feature: Opportunities hub – saved jobs
    Input: save a job twice, list saved only, unsave
    Expected: saved flag set once; saved_only returns just that job; unsave clears it; unknown job 404"""
    headers = candidate_with(client)
    for _ in range(2):
        assert client.post("/api/candidate/saved-jobs", headers=headers, json={"jd_id": software_job["jd_id"]}).status_code == 201
    saved = client.get("/api/candidate/opportunities", headers=headers, params={"saved_only": True}).json()
    assert [r["jd_id"] for r in saved["results"]] == [software_job["jd_id"]] and saved["saved_count"] == 1
    assert client.delete(f"/api/candidate/saved-jobs/{software_job['jd_id']}", headers=headers).status_code == 200
    assert client.get("/api/candidate/opportunities", headers=headers, params={"saved_only": True}).json()["results"] == []
    assert client.post("/api/candidate/saved-jobs", headers=headers, json={"jd_id": "nope"}).status_code == 404


def test_recommendations_rank_by_fit_explain_and_skip_applied(client, software_job):
    """Feature: Recommended Jobs – ranking and explanations
    Input: strong backend resume; then apply to the top recommendation
    Expected: backend role ranked first as a strong match with strengths; weak resume gets gaps; applied roles drop out"""
    headers = candidate_with(client)
    recs = client.get("/api/candidate/recommendations", headers=headers).json()
    assert recs["has_resume"] and recs["results"][0]["jd_id"] == software_job["jd_id"]
    top = recs["results"][0]["fit"]
    assert top["band"] == "STRONG" and top["strengths"] and top["summary"]
    assert client.post("/api/candidate/apply", headers=headers, json={"jd_id": software_job["jd_id"]}).status_code == 200
    after = client.get("/api/candidate/recommendations", headers=headers).json()["results"]
    assert software_job["jd_id"] not in [r["jd_id"] for r in after]

    weak = candidate_with(client, WEAK_RESUME, "Weak Seeker")
    weak_fit = next(r["fit"] for r in client.get("/api/candidate/opportunities", headers=weak).json()["results"]
                    if r["jd_id"] == software_job["jd_id"])
    assert weak_fit["band"] in ("PARTIAL", "STRETCH") and any("Python" in g for g in weak_fit["gaps"])


def test_recommendations_need_a_resume(client):
    """Feature: Recommended Jobs – no resume
    Input: new account without a resume
    Expected: has_resume false, no results, fit unavailable in the hub"""
    headers, _ = register_candidate(client, "No Resume Yet")
    assert client.get("/api/candidate/recommendations", headers=headers).json() == {
        "has_resume": False, "results": [], "notice": "Upload your resume to get recommendations."}
    first = client.get("/api/candidate/opportunities", headers=headers).json()["results"][0]
    assert first["fit"]["available"] is False


def test_hr_sets_listing_details(client, hr_headers):
    """Feature: Jobs – listing details
    Input: create a job with location, remote mode and salary; update details; invalid salary range
    Expected: values stored and shown to candidates; min above max rejected with 422"""
    job = client.post("/api/jobs/", headers=hr_headers, json={
        "title": "Support Engineer", "department": "Support", "description": "Resolve customer tickets and improve runbooks for the platform.",
        "required_skills": ["Linux"], "location": "Chennai", "work_mode": "HYBRID", "employment_type": "CONTRACT",
        "salary_min": 500000, "salary_max": 700000, "salary_currency": "inr"}).json()
    assert job["location"] == "Chennai" and job["salary_currency"] == "INR"
    updated = client.patch(f"/api/jobs/{job['jd_id']}/details", headers=hr_headers, json={"work_mode": "REMOTE"}).json()
    assert updated["work_mode"] == "REMOTE" and updated["location"] == "Chennai"
    assert client.patch(f"/api/jobs/{job['jd_id']}/details", headers=hr_headers, json={"salary_min": 900000}).status_code == 422
    assert client.post("/api/jobs/", headers=hr_headers, json={
        "title": "Bad Range", "department": "Support", "description": "Resolve customer tickets and improve runbooks for the platform.",
        "required_skills": ["Linux"], "salary_min": 9, "salary_max": 1}).status_code == 422
    headers = candidate_with(client)
    listed = next(r for r in client.get("/api/candidate/opportunities", headers=headers).json()["results"] if r["jd_id"] == job["jd_id"])
    assert listed["employment_type"] == "CONTRACT" and listed["salary_max"] == 700000


def test_filter_options_are_never_empty(client):
    """Feature: Opportunities hub – filter options
    Input: candidate opens the hub
    Expected: work mode, job type and location offer the full fixed lists, whatever the open jobs use"""
    headers = candidate_with(client)
    facets = client.get("/api/candidate/opportunities", headers=headers).json()["facets"]
    assert facets["work_modes"] == ["REMOTE", "HYBRID", "ONSITE"]
    assert facets["employment_types"] == ["FULL_TIME", "PART_TIME", "CONTRACT", "INTERNSHIP"]
    assert facets["locations"][:9] == ["Bengaluru", "Hyderabad", "Pune", "Mumbai", "Chennai", "Delhi NCR", "Kolkata", "Ahmedabad", "Kochi"]
    assert "Remote" not in facets["locations"]


def test_existing_jobs_get_listing_fields_backfilled(db):
    """Feature: listing backfill for jobs created before location, work mode and job type existed
    Input: a job with none of the three, a dataset job with none, and a job whose location says Remote
    Expected: defaults, the dataset category's listing, and Remote moved to work mode; values already set are kept"""
    from app.database.models import JobDescription
    from app.services.tenancy import backfill_job_listings
    base = dict(rubric_version="1.0", department="X", description="d", required_skills=["SQL"], min_experience=0)
    try:
        db.add_all([JobDescription(jd_id="JD-OLD", title="Old", **base),
                    JobDescription(jd_id="JD-REM", title="Remote one", location="Remote", employment_type="CONTRACT", **base)])
        finance = db.get(JobDescription, "JD-KAG-FINANCE") or JobDescription(jd_id="JD-KAG-FINANCE", title="Finance", **base)
        finance.location = finance.work_mode = finance.employment_type = None
        db.add(finance)
        db.flush()
        assert backfill_job_listings(db) >= 3
        get = lambda i: db.get(JobDescription, i)
        assert (get("JD-OLD").location, get("JD-OLD").work_mode, get("JD-OLD").employment_type) == ("Bengaluru", "ONSITE", "FULL_TIME")
        assert (get("JD-KAG-FINANCE").location, get("JD-KAG-FINANCE").work_mode) == ("Mumbai", "HYBRID")
        assert (get("JD-REM").location, get("JD-REM").work_mode, get("JD-REM").employment_type) == ("Bengaluru", "REMOTE", "CONTRACT")
    finally:
        db.rollback()
