import { describe, expect, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { tc } from "../test/tc";
import { ToastProvider } from "../components/ui";

vi.mock("../services/api", () => ({
  getInbox: vi.fn(), getConversation: vi.fn(), sendFirstMessage: vi.fn(), sendMessage: vi.fn(), draftMessage: vi.fn(),
  getMyInbox: vi.fn(), getMyConversation: vi.fn(), replyAsCandidate: vi.fn(), respondToInterview: vi.fn(),
}));
import * as api from "../services/api";
import { CandidateInbox, HRInbox } from "./Inbox";

const CONV = { conversation_id: "C1", candidate_id: "A1", candidate_name: "Robin", job_title: "Backend Engineer", company_name: "Acme",
  subject: "Your application for Backend Engineer at Acme", unread: 1, last_message: { preview: "Interview?" } };
const INVITE = { message_id: "M1", sender_type: "HR", sender_name: "Sarah", kind: "INTERVIEW_INVITE", body: "Let's talk.", created_at: "2026-12-14T10:00:00",
  interview: { slots: ["2026-12-20T10:00:00", "2026-12-21T15:00:00"], mode: "VIDEO", duration_minutes: 45, status: "PENDING", details: "" } };
const wrap = (el) => render(<ToastProvider>{el}</ToastProvider>);

describe("Inbox", () => {
  tc("Candidate inbox – accept interview time", "candidate opens an interview invite and accepts the second time", "respondToInterview called with that slot", async () => {
    api.getMyInbox.mockResolvedValue({ conversations: [CONV], unread_total: 1 });
    api.getMyConversation.mockResolvedValue({ ...CONV, messages: [INVITE] });
    api.respondToInterview.mockResolvedValue({});
    wrap(<CandidateInbox query="" onRead={vi.fn()} />);
    const buttons = await screen.findAllByRole("button", { name: "Accept this time" });
    fireEvent.click(buttons[1]);
    await waitFor(() => expect(api.respondToInterview).toHaveBeenCalledWith("C1", { message_id: "M1", accept: true, slot: "2026-12-21T15:00:00" }));
  });
  tc("Recruiter inbox – AI draft then send", "recruiter drafts an interview invite with AI and sends it", "draft fills the message, type switches to interview invite, send marks it AI-assisted with a proposed time", async () => {
    api.getInbox.mockResolvedValue({ conversations: [CONV], unread_total: 0 });
    api.getConversation.mockResolvedValue({ ...CONV, candidate_email: "r@x.org", messages: [] });
    api.draftMessage.mockResolvedValue({ subject: "Interview", body: "Hi Robin, we'd like to interview you.", generator: "template" });
    api.sendMessage.mockResolvedValue({});
    wrap(<HRInbox query="c=C1" />);
    fireEvent.change(await screen.findByLabelText("Draft purpose"), { target: { value: "INTERVIEW_INVITE" } });
    fireEvent.click(screen.getByRole("button", { name: /Draft with AI/ }));
    await waitFor(() => expect(screen.getByLabelText("Message")).toHaveValue("Hi Robin, we'd like to interview you."));
    expect(screen.getByLabelText("Message type")).toHaveValue("INTERVIEW_INVITE");
    fireEvent.click(screen.getByRole("button", { name: /^Send/ }));
    await waitFor(() => expect(api.sendMessage).toHaveBeenCalled());
    const [id, payload] = api.sendMessage.mock.calls[0];
    expect(id).toBe("C1");
    expect(payload).toMatchObject({ kind: "INTERVIEW_INVITE", ai_assisted: true, send_email: true });
    expect(payload.interview.slots).toHaveLength(1);
  });
});
