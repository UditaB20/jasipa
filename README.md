# JASIPA — Job Applicant Screening & Interview Panel Agent

JASIPA takes a candidate from resume screening through skill assessment to an interview-panel recommendation, runs a bias check against every merged decision, and leaves the final decision to a person.

> **Governance rule:** the system never rejects or hires anyone. Agents score evidence and route candidates to a reviewer; every application is closed by an authenticated HR reviewer, with the bias check for that exact panel decision recorded alongside the decision in a tamper-evident audit log.

## Workflow

```mermaid
flowchart LR
    JD[Job + versioned rubric] --> QG[QuestionGenerationAgent]
    R[Resume PDF/DOCX] --> P[Parser: skills, education, experience, projects]
    QG --> A[Candidate assessments: MCQ, coding, scenario, STAR]
    A --> SB[Sandboxed code execution]
    subgraph Swarm["LangGraph swarm"]
      S[Resume-Screener]
      K[Skill-Assessor]
      C[Culture-Fit]
    end
    P --> S
    SB --> K
    A --> C
    S & K & C --> PC[Panel Coordinator]
    PC --> B[Bias check]
    B --> H[Human decision\n1 or 2 reviewers]
    H --> L[(Audit log + candidate history)]
```

| Component | Implementation |
| --- | --- |
| Tools | `resume_screen` → `ResumeScreenerAgent`, `skill_assess` → `SkillAssessorAgent` (+ code sandbox), `bias_check` → `BiasCheckerAgent` |
| Skill (rubric) | Versioned, JD-anchored rubric per job (`rubrics` table). Editing creates a new version; past decisions keep theirs. |
| Memory | Candidate stage machine, per-round panel history (`round_number`) fed back into the panel, full audit history. |
| Connector (MCP) | ATS tools over MCP stdio (`python -m app.mcp.stdio_server`) and `/api/mcp`. Recording a human decision is not exposed. |
| Orchestration | LangGraph: dispatch → (screen, skills, culture in parallel) → panel coordinator → bias check. Nodes are pure; persistence happens sequentially in the fan-in. |
| Governance | Panel can only route (`PROCEED_TO_HUMAN_REVIEW`, `HUMAN_REVIEW_REQUIRED`, `ADDITIONAL_INFORMATION_REQUIRED`). Escalated decisions require two different reviewers who agree. |

## Company workspaces and application routing

Each hiring company has its own workspace (`companies`), with members (`users`) in one of three roles: company admin, recruiter or reviewer. Anyone can create a workspace from the sign-in page ("I'm hiring"); admins add members on **Company & team**.

* A job belongs to the company that created it and has an owner and a hiring team (`job_team_members`), set on the job's **Hiring team** tab.
* A candidate signs in with a portal profile (`candidate_profiles`) and can apply to any number of open jobs across companies. Each application is its own record (a `candidates` row) holding a copy of the resume as submitted, so the evaluation, assessments, panel, bias check, decisions and audit trail stay per application.
* An application is visible only inside the company that posted the job, and there only to the job's owner, its hiring team and company admins. Anything outside a user's scope answers 404. Two-reviewer sign-offs therefore always come from the same company.
* Dashboard counts, bias statistics, hiring outcomes, agent telemetry and the audit log are computed per company. The audit hash chain is shared and still verified end to end; each entry records its company (hash version 3).
* Existing databases are upgraded on start-up: jobs and candidates without a company move to the default workspace (JASIPA Labs), whose original HR accounts become its members and every job's hiring team, and portal accounts get a profile.

## Opportunities hub and Recommended Jobs

Candidates browse every open role across companies on **Opportunities**. They can search by keyword and filter by location, work mode, job type, company, skill and their experience, then sort by best match, newest or salary. Any role can be saved for later.

Each role shows the candidate's fit (Strong, Good, Partial or Stretch, with a 0–100 score) and **why**: the required and preferred skills their resume shows, the skill gaps, and whether their stated experience meets the minimum. The **Recommended for you** feed ranks roles they have not applied to by that fit. Fit uses the same deterministic matcher the Resume-Screener falls back to (`app/services/job_matching.py`), so it is instant, needs no LLM and is cached per resume and job version. It is guidance for the candidate only: it is not stored on applications, not shown to recruiters and not used in screening or decisions. HR sets location, work mode, job type and salary range when creating a job (`PATCH /api/jobs/{id}/details` to change them); these never affect scoring.

## Transparent application pipeline

Every stage change on an application, wherever it happens in the pipeline, is recorded as a timestamped, plain-language event (`application_events`). For each application, a candidate's **My applications** page shows:

* each step with the time it was reached
* the current status and what happens next
* the hiring team's optional message when a decision is final
* resume-evidence feedback after the decision: which requirements their resume showed and which it did not
* how the application is handled: the same assessment as every applicant, a fairness check, a human decision, and the number of tamper-evident audit entries

The page refreshes itself while it is open. Candidates never see scores, rankings, cohort data or reviewer notes.

Recruiters get a **Pipeline** tab on each job. It shows applicants by step, pre-ranked by the panel's merged score (or the screening score before the panel runs), with the panel recommendation, bias-check status, two-reviewer flag and time in stage. It only lists applicants the user is allowed to see.

## Recruiter–candidate inbox

Each application has one conversation between the candidate and the company that owns the job. Only people who can see the application can read or send messages in it.

* **Recruiters** open the **Inbox** (with an unread count), or click **Message** on an applicant's page. They can send a message, an update, or an **interview invite** with one to five proposed times, a mode (video, phone or on-site) and a duration.
* **Draft with AI** writes a first draft from the job and stage only (never scores, cohort data or reviewer notes). Drafts are marked as AI-assisted, use a template when no LLM is configured, and are written to the audit log.
* **Candidates** read their conversations under **Messages**. They can reply, accept one proposed time or decline them all.
* A final hiring decision posts a status update in the conversation automatically, with the team's optional message.

Email: messages from the hiring team are also "emailed". Until an email provider is chosen, `EMAIL_BACKEND=log` writes each email to the server log and the `outbound_emails` table instead of sending it.

## Candidate Evaluation & Swarm Overview

<p align="center">
  <img src="docs/screenshots/06-panel-bias.png" alt="JASIPA Candidate Evaluation & Multi-Agent Swarm Overview" width="95%" />
  <br />
  <em>Candidate Evaluation Overview: Independent evaluations from the Resume, Technical (code sandbox), and Behavioral agents synthesized by the Panel Coordinator with attached bias check and human-in-the-loop decision routing.</em>
</p>

## Key behaviour

**Question generation.** `QuestionGenerationAgent` builds each job's assessment from its responsibilities, required skills, proficiency level (from minimum experience) and rubric competencies: MCQs, a coding challenge (only when required skills involve programming), scenario questions tied to stated responsibilities, and one STAR question per rubric competency. With an LLM configured, generated items are schema-validated and coding challenges are accepted only if their reference solution passes their own tests in the sandbox; otherwise a deterministic skill-driven generator is used. Sets are cached per job + rubric version, and each applicant is pinned to the set they were shown.

**Code execution.** Candidate code runs in a separate interpreter with a cleared environment, empty working directory, CPU/memory/file-size/process limits, an irremovable audit hook blocking network, subprocess, file-write and filesystem-listing operations, a restricted import list, and per-test plus wall-clock time limits. Expected outputs never enter the sandbox; results are judged in the parent. `SANDBOX_BACKEND=docker` adds a network-less, read-only container. Candidates can run the visible examples (rate limited); hidden tests run on submission.

**Bias checks.** Selection rates by cohort at the AI recommendation and human decision stages with Wilson intervals, four-fifths impact ratios, Fisher's exact tests, minimum group sizes and fragility flags. Results are shown in three states (*Disparity detected*, *No indicator detected*, *Insufficient data*) with significance as a separate qualifier; only the four-fifths screen raises a warning, and insufficient data is never presented as fairness. See [backend/docs/BIAS_AND_OUTCOMES.md](backend/docs/BIAS_AND_OUTCOMES.md).

**Resume upload.** HR (new or existing candidate) and candidates (self-service) can upload PDF or DOCX up to 5 MB. Files are validated by extension and signature, stored under random names, never served statically, and parsed into skills, education, experience (stated or from dated roles) and projects. Active applications are re-screened automatically; resumes are locked once a panel evaluation exists.

## Running locally

Requirements: Python 3.10+ and Node 18+.

```bash
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/seed_data.py --demo-accounts
LLM_PROVIDER=mock .venv/bin/uvicorn app.main:app --reload --port 8000
```

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The seed script resets the database and imports 8 resumes per category from six categories of the Kaggle Resume Dataset (`Resume.csv` in the repository root), each with an authored job description, and screens them. Dataset records are marked `source=dataset_import`, have no cohort label and no assessments, and are kept apart from real applicants; no synthetic candidates, answers or decisions are created. Accounts (also shown on the sign-in page in development builds):

| Account | Password | Use |
| --- | --- | --- |
| hr@jasipa.ai | admin123 | JASIPA Labs company admin (sees every application in the company; platform admin) |
| recruiter@jasipa.ai | admin123 | JASIPA Labs recruiter (sees applications for jobs they own or are on the hiring team of) |
| reviewer@jasipa.ai | reviewer123 | JASIPA Labs reviewer, second reviewer for two-reviewer decisions |
| admin@northwind.example | northwind123 | Northwind Analytics admin, a second isolated company (with `--demo-accounts`) |
| student@jasipa.ai | student123 | Empty candidate portal account (with `--demo-accounts`) |
| candidate@jasipa.ai | candidate123 | Second empty candidate account (with `--demo-accounts`) |

Set `GEMINI_API_KEY` and `LLM_PROVIDER=gemini` to enable LLM scoring, question generation and summaries; everything works without them. Set `SECRET_KEY` outside local development (a random per-process key is used otherwise, so sessions reset on restart). See `.env.example` for all settings.

Import more Kaggle resumes without resetting: `.venv/bin/python scripts/import_dataset.py ../Resume.csv`. A demo walkthrough and known constraints are in [docs/ENGINEERING_NOTES.md](docs/ENGINEERING_NOTES.md).

### Docker

```bash
SECRET_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(48))") docker compose up --build
```

`SEED_DEMO_DATA=true` (default) resets and seeds the database on every backend start; set it to `false` to keep data.

## Tests

```bash
python scripts/run_all_tests.py        # pytest + Vitest + Playwright; writes docs/test-results/
cd backend && .venv/bin/python -m pytest
cd frontend && npm test                # component tests
cd frontend && npm run test:e2e        # needs: npx playwright install chromium
```

`run_all_tests.py` writes the executed test-case table (`TEST_CASES.md`, `test_cases.csv`, `summary.json`) from the runners' result files. The backend suite runs against an isolated, freshly seeded SQLite database and covers authentication and data isolation, sandbox correctness and escape attempts, question generation and validation, resume parsing and upload errors, small-cohort statistics, the end-to-end pipeline, two-reviewer decisions, MCP, and audit-chain tamper detection.

## Project deliverables

* Report: [docs/report/main.pdf](docs/report/main.pdf) (LaTeX sources in `docs/report`, built with `tectonic -X compile main.tex`)
* Presentation: [docs/presentation/JASIPA_presentation.pptx](docs/presentation/JASIPA_presentation.pptx) (+ PDF; `build_deck.py`)
* Poster (A1): [docs/poster/JASIPA_poster.pdf](docs/poster/JASIPA_poster.pdf) (`build_poster.py`)
* Test results: [docs/test-results/TEST_CASES.md](docs/test-results/TEST_CASES.md)
* Engineering notes (bias status, learning, regeneration fix, demo): [docs/ENGINEERING_NOTES.md](docs/ENGINEERING_NOTES.md)
