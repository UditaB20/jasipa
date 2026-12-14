import { describe, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { tc } from "../test/tc";

vi.mock("../services/api", () => ({ getApplicationStatus: vi.fn() }));
import * as api from "../services/api";
import ApplicationStatus from "./ApplicationStatus";

const STATUS = {
  application_id: "A1", job_title: "Backend Engineer", company_name: "Acme", current_stage: "DECIDED",
  applied_at: "2026-12-01T10:00:00", last_update_at: "2026-12-10T10:00:00", days_since_update: 4,
  status: { title: "Not moving forward", message: "The hiring team decided not to move forward.\n\nMessage from the hiring team: Thanks!", outcome: "NOT_SELECTED" },
  next_step: null,
  steps: [{ key: "APPLIED", label: "Application received", status: "COMPLETED", reached_at: "2026-12-01T10:00:00" },
          { key: "DECIDED", label: "Decision", status: "COMPLETED", reached_at: "2026-12-10T10:00:00" }],
  events: [{ stage: "DECIDED", title: "Not moving forward", message: "Decided.", outcome: "NOT_SELECTED", at: "2026-12-10T10:00:00" }],
  feedback: { strengths: ["Your resume showed: Python."], gaps: ["The team found no resume evidence for: SQL."], note: "Based on the role's published requirements." },
  assurances: [{ key: "human_decision", done: true, text: "A person on the hiring team makes the decision." }],
};

describe("Application status", () => {
  tc("Candidate status – decided application", "status with outcome, team message, feedback and assurances", "outcome title, team message, feedback and assurance text are shown; no score is rendered", async () => {
    api.getApplicationStatus.mockResolvedValue(STATUS);
    const { container } = render(<ApplicationStatus appId="A1" />);
    expect(await screen.findByText("Backend Engineer at Acme")).toBeInTheDocument();
    expect(screen.getAllByText("Not moving forward").length).toBeGreaterThan(0);
    expect(screen.getByText(/Message from the hiring team: Thanks!/)).toBeInTheDocument();
    expect(screen.getByText("The team found no resume evidence for: SQL.")).toBeInTheDocument();
    expect(screen.getByText("A person on the hiring team makes the decision.")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/score|\d+%/i);
    expect(api.getApplicationStatus).toHaveBeenCalledWith("A1");
  });
});
