import { describe, expect, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { tc } from "../test/tc";
import { ToastProvider } from "../components/ui";
import { formatSalary } from "../lib/format";

vi.mock("../services/api", () => ({ applyCandidateJob: vi.fn(), saveJob: vi.fn(), unsaveJob: vi.fn(), getOpportunities: vi.fn(), getRecommendations: vi.fn() }));
import * as api from "../services/api";
import { JobCard } from "./Opportunities";

const JOB = {
  jd_id: "J1", title: "Backend Engineer", company_name: "Acme", location: "Pune", work_mode: "HYBRID", employment_type: "FULL_TIME",
  min_experience: 3, salary_min: 900000, salary_max: 1500000, salary_currency: "INR", description: "Build services.\nMore detail.",
  required_skills: ["Python", "SQL"], preferred_skills: [], applied: false, saved: false,
  fit: { available: true, score: 72, band: "GOOD", band_label: "Good match", summary: "You cover most of what this role asks for.",
    strengths: ["Your resume shows 1 of 2 required skills: Python."], gaps: ["No evidence in your resume for required skill: SQL."],
    matched_skills: ["Python"], missing_skills: ["SQL"] },
};
const renderCard = (job = JOB, onChanged = vi.fn()) => render(<ToastProvider><JobCard job={job} onChanged={onChanged} /></ToastProvider>);

describe("Opportunities", () => {
  tc("Job card – fit explanation", "job with a Good match fit", "band and score shown; Why this matches reveals strengths and skill gaps", () => {
    renderCard();
    expect(screen.getByText(/Good match · 72%/)).toBeInTheDocument();
    expect(screen.getByText(/Acme · Pune · Hybrid · Full-time · 3\+ yrs/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Why this matches" }));
    expect(screen.getByText(/1 of 2 required skills/)).toBeInTheDocument();
    expect(screen.getByText(/required skill: SQL/)).toBeInTheDocument();
  });
  tc("Job card – save", "click the bookmark on an unsaved job", "saveJob called with the job id; list refreshed", async () => {
    api.saveJob.mockResolvedValue({ saved: true });
    const onChanged = vi.fn();
    renderCard(JOB, onChanged);
    fireEvent.click(screen.getByRole("button", { name: "Save Backend Engineer" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(api.saveJob).toHaveBeenCalledWith("J1");
  });
  tc("Job card – applied and no-resume states", "applied job; job without fit (no resume)", "Applied badge instead of Apply; Apply disabled without a resume", () => {
    const { unmount } = renderCard({ ...JOB, applied: true, application_id: "A1" });
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull();
    expect(screen.getByText("Applied")).toBeInTheDocument();
    unmount();
    renderCard({ ...JOB, fit: { available: false, strengths: [], gaps: [] } });
    expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled();
  });
  tc("Salary format", "INR lakhs range, USD range, none", "₹9 – 15 LPA; USD 90,000 – 120,000; null", () => {
    expect(formatSalary(JOB)).toBe("₹9 – 15 LPA");
    expect(formatSalary({ salary_min: 90000, salary_max: 120000, salary_currency: "USD" })).toBe("USD 90,000 – 120,000");
    expect(formatSalary({})).toBeNull();
  });
});
