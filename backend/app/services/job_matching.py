"""Candidate-to-job fit for the Opportunities hub and Recommended Jobs feed.

Reuses the deterministic resume matcher the Resume-Screener falls back to (RegexStrategy), so a candidate
sees the same kind of evidence a recruiter's screening would use: which required and preferred skills the
resume shows, which are missing, and whether stated experience meets the minimum. It runs in
milliseconds and needs no LLM, so every open job can be ranked on each request. Results are cached per
(resume version, job version).

This is guidance for the candidate only. It is never stored on an application, never shown to recruiters and
never used in screening or decisions.
"""
import hashlib
import json
import threading
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from app.agents.base_agent import RegexStrategy
from app.database.models import JobDescription

_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_CACHE_LIMIT = 5000
_lock = threading.Lock()

STRONG, GOOD, PARTIAL, STRETCH = "STRONG", "GOOD", "PARTIAL", "STRETCH"
BAND_LABELS = {STRONG: "Strong match", GOOD: "Good match", PARTIAL: "Partial match", STRETCH: "Stretch role"}


def _job_signature(jd: JobDescription) -> str:
    body = [jd.jd_id, jd.required_skills or [], jd.preferred_skills or [], jd.min_experience, jd.education_requirement]
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _band(score: float, missing_required: int, required: int, experience_ok: bool) -> str:
    coverage = 1 - (missing_required / required) if required else 1.0
    if score >= 80 and coverage >= 0.99 and experience_ok:
        return STRONG
    if score >= 65 and coverage >= 0.6:
        return GOOD
    if score >= 45:
        return PARTIAL
    return STRETCH


def job_fit(resume_text: Optional[str], resume_hash: Optional[str], experience_years: float, jd: JobDescription) -> Dict[str, Any]:
    """Fit of one resume to one job: score 0-100, band, strengths, gaps and a one-line summary."""
    if not resume_text or len((resume_text or "").strip()) < 30:
        return {"available": False, "score": None, "band": None, "band_label": None, "strengths": [], "gaps": [],
                "summary": "Upload your resume to see how well you match this role."}
    key = f"{resume_hash or hashlib.sha256(resume_text.encode()).hexdigest()}:{_job_signature(jd)}"
    with _lock:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]

    required = list(jd.required_skills or [])
    preferred = list(jd.preferred_skills or [])
    data = RegexStrategy().evaluate(resume_text=resume_text, profile_experience_years=experience_years or 0.0,
                                    jd_data={"required_skills": required, "preferred_skills": preferred,
                                             "min_experience": jd.min_experience}, rubric_data={})["data"]
    matched = data.get("matched_requirements", [])
    missing = data.get("missing_requirements", [])
    matched_pref = data.get("matched_preferred", [])
    missing_pref = [s for s in preferred if s not in matched_pref]
    experience = float(data.get("experience_years") or 0.0)
    minimum = float(jd.min_experience or 0)
    experience_ok = bool(data.get("experience_match", True))

    strengths: List[str] = []
    gaps: List[str] = []
    if matched:
        strengths.append(f"Your resume shows {len(matched)} of {len(required)} required skills: {', '.join(matched)}.")
    if matched_pref:
        strengths.append(f"Also shows preferred skills: {', '.join(matched_pref)}.")
    if minimum and experience >= minimum:
        strengths.append(f"{experience:g} years of experience meets the {minimum:g}+ years asked for.")
    elif not minimum:
        strengths.append("No minimum experience is required.")
    if missing:
        gaps.append(f"No evidence in your resume for required skill{'s' if len(missing) > 1 else ''}: {', '.join(missing)}.")
    if missing_pref:
        gaps.append(f"Nice to have, not found: {', '.join(missing_pref)}.")
    if minimum and experience < minimum:
        gaps.append(f"Asks for {minimum:g}+ years; your resume states {experience:g}." if experience
                    else f"Asks for {minimum:g}+ years; your resume does not state your years of experience.")

    score = float(data.get("score") or 0.0)
    band = _band(score, len(missing), len(required), experience_ok)
    summary = {
        STRONG: "You meet every required skill and the experience level.",
        GOOD: "You cover most of what this role asks for.",
        PARTIAL: "You match part of this role; see the gaps below.",
        STRETCH: "This would be a stretch based on your current resume.",
    }[band]
    result = {"available": True, "score": round(score), "band": band, "band_label": BAND_LABELS[band],
              "matched_skills": matched, "missing_skills": missing, "matched_preferred": matched_pref,
              "missing_preferred": missing_pref, "experience_years": experience, "min_experience": minimum,
              "strengths": strengths, "gaps": gaps, "summary": summary}
    with _lock:
        _CACHE[key] = result
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return result
