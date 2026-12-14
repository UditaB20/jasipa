import { useEffect, useState } from "react";
import { ArrowLeft, CalendarClock, Inbox as InboxIcon, Mail, Send, Sparkles } from "lucide-react";
import {
  draftMessage, getConversation, getInbox, getMyConversation, getMyInbox, replyAsCandidate, respondToInterview, sendFirstMessage, sendMessage,
} from "../services/api";
import { Alert, Badge, Card, EmptyState, ErrorState, Field, LoadingBlock, PageHeader, PageLoading, Spinner, fmtDateTime, initials, useAsync, useToast } from "../components/ui";

const POLL_MS = 20000;
const KIND_LABEL = { INTERVIEW_INVITE: "Interview invite", INTERVIEW_RESPONSE: "Interview response", STATUS_UPDATE: "Status update" };
const MODE_LABEL = { VIDEO: "Video call", PHONE: "Phone call", ONSITE: "On-site" };
const DRAFTS = [["OUTREACH", "Outreach"], ["INTERVIEW_INVITE", "Interview invite"], ["STATUS_UPDATE", "Status update"], ["FEEDBACK", "Feedback"], ["REJECTION", "Not moving forward"]];

function usePolling(reload, active = true) {
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => { if (!document.hidden) reload(); }, POLL_MS);
    return () => clearInterval(timer);
  }, [reload, active]);
}

function ConversationList({ items, selectedId, hrefFor, emptyText, forCandidate = false }) {
  if (!items.length) return <Card><EmptyState icon={InboxIcon} title="No conversations yet">{emptyText}</EmptyState></Card>;
  return (
    <Card pad={false}>
      {items.map((c) => (
        <a key={c.conversation_id} href={hrefFor(c)} className={`list-item clickable ${c.conversation_id === selectedId ? "selected" : ""}`} style={{ justifyContent: "flex-start" }}>
          <div className="avatar" aria-hidden="true">{initials(forCandidate ? c.company_name : c.candidate_name)}</div>
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="cell-title">{forCandidate ? c.company_name : c.candidate_name}</div>
            <div className="cell-sub">{c.job_title}</div>
            {c.last_message && <div className="xs dim" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.last_message.preview}</div>}
          </div>
          {c.unread > 0 && <Badge tone="accent">{c.unread}</Badge>}
        </a>
      ))}
    </Card>
  );
}
const hrHref = (c) => `#/inbox?c=${c.conversation_id}`;
const candidateHref = (c) => `#/messages?c=${c.conversation_id}`;

function MessageBubble({ m, mine, onRespond }) {
  const iv = m.interview;
  return (
    <div className={`bubble ${mine ? "mine" : ""} ${m.sender_type === "SYSTEM" ? "system" : ""}`}>
      <div className="bubble-meta xs dim">
        <span>{m.sender_name || (m.sender_type === "CANDIDATE" ? "Candidate" : "Hiring team")}{KIND_LABEL[m.kind] ? ` · ${KIND_LABEL[m.kind]}` : ""}</span>
        <span>{fmtDateTime(m.created_at)}{m.emailed ? " · emailed" : ""}{m.ai_assisted ? " · AI-assisted draft" : ""}</span>
      </div>
      <p className="small mt-4" style={{ whiteSpace: "pre-wrap", margin: "4px 0 0" }}>{m.body}</p>
      {m.kind === "INTERVIEW_RESPONSE" && iv?.chosen_slot && (
        <div className="small mt-4"><CalendarClock size={14} /> {fmtDateTime(iv.chosen_slot)}</div>
      )}
      {m.kind === "INTERVIEW_INVITE" && iv && (
        <div className="inset mt-8">
          <div className="small" style={{ fontWeight: 600 }}><CalendarClock size={14} /> {MODE_LABEL[iv.mode] || iv.mode} · {iv.duration_minutes} min</div>
          {iv.details && <div className="xs dim mt-4">{iv.details}</div>}
          <div className="stack-sm mt-8">
            {iv.slots.map((slot) => (
              <div key={slot} className="row-between">
                <span className="small">{fmtDateTime(slot)}</span>
                {iv.status === "ACCEPTED" && iv.chosen_slot === slot && <Badge tone="success">Accepted</Badge>}
                {iv.status === "PENDING" && onRespond && <button className="btn btn-primary btn-sm" onClick={() => onRespond(m, slot)}>Accept this time</button>}
              </div>
            ))}
          </div>
          {iv.status === "DECLINED" && <div className="mt-8"><Badge>Declined</Badge></div>}
          {iv.status === "PENDING" && onRespond && <button className="link-btn small mt-8" onClick={() => onRespond(m, null)}>None of these work</button>}
          {iv.status === "PENDING" && !onRespond && <div className="xs dim mt-8">Waiting for the candidate to choose a time.</div>}
        </div>
      )}
    </div>
  );
}

function localSlot() {
  const d = new Date(Date.now() + 2 * 86400000);
  d.setHours(10, 0, 0, 0);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function Composer({ candidateId, conversationId, onSent }) {
  const toast = useToast();
  const [kind, setKind] = useState("MESSAGE");
  const [body, setBody] = useState("");
  const [email, setEmail] = useState(true);
  const [aiAssisted, setAiAssisted] = useState(false);
  const [purpose, setPurpose] = useState("OUTREACH");
  const [slots, setSlots] = useState([localSlot()]);
  const [mode, setMode] = useState("VIDEO");
  const [duration, setDuration] = useState(45);
  const [details, setDetails] = useState("");
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);

  const draft = async () => {
    setBusy("draft");
    setError(null);
    try {
      const d = await draftMessage({ candidate_id: candidateId, purpose, notes: body && !aiAssisted ? body : "" });
      setBody(d.body);
      setAiAssisted(true);
      if (purpose === "INTERVIEW_INVITE") setKind("INTERVIEW_INVITE");
      if (purpose === "STATUS_UPDATE") setKind("STATUS_UPDATE");
      toast(d.generator === "llm" ? "AI draft ready. Review and edit before sending." : "Template draft ready (no AI model configured). Review before sending.");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };
  const send = async () => {
    if (!body.trim()) return setError("Write a message first.");
    setBusy("send");
    setError(null);
    const payload = { kind, body, send_email: email, ai_assisted: aiAssisted,
      interview: kind === "INTERVIEW_INVITE" ? { slots: slots.filter(Boolean).map((s) => new Date(s).toISOString()), mode, duration_minutes: Number(duration), details } : undefined };
    try {
      const res = conversationId ? await sendMessage(conversationId, payload) : await sendFirstMessage({ ...payload, candidate_id: candidateId });
      setBody("");
      setAiAssisted(false);
      setKind("MESSAGE");
      toast(email ? "Sent, and emailed to the candidate." : "Sent.");
      await onSent(res.conversation_id || conversationId);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="stack composer">
      <div className="row wrap" style={{ gap: 8 }}>
        <select className="select" style={{ width: 170 }} value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Message type">
          <option value="MESSAGE">Message</option><option value="INTERVIEW_INVITE">Interview invite</option><option value="STATUS_UPDATE">Status update</option>
        </select>
        <div className="row" style={{ gap: 6, marginLeft: "auto" }}>
          <select className="select" style={{ width: 170 }} value={purpose} onChange={(e) => setPurpose(e.target.value)} aria-label="Draft purpose">
            {DRAFTS.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
          <button className="btn btn-secondary btn-sm" onClick={draft} disabled={!!busy} title="Uses job-related facts only: never scores, cohort or bias data">
            {busy === "draft" ? <Spinner /> : <Sparkles size={13} />}Draft with AI
          </button>
        </div>
      </div>
      <textarea className="textarea" rows={6} value={body} onChange={(e) => setBody(e.target.value)} maxLength={8000} aria-label="Message"
        placeholder="Write to the candidate. Tip: type key points, then Draft with AI to turn them into a message." />
      {kind === "INTERVIEW_INVITE" && (
        <div className="inset stack-sm">
          <div className="xs dim">Proposed times (the candidate picks one)</div>
          {slots.map((slot, i) => (
            <div key={i} className="row" style={{ gap: 6 }}>
              <input className="input" type="datetime-local" value={slot} aria-label={`Proposed time ${i + 1}`}
                onChange={(e) => setSlots(slots.map((s, j) => (j === i ? e.target.value : s)))} />
              {slots.length > 1 && <button className="btn btn-ghost btn-sm" onClick={() => setSlots(slots.filter((_, j) => j !== i))}>Remove</button>}
            </div>
          ))}
          {slots.length < 5 && <button className="link-btn small" onClick={() => setSlots([...slots, localSlot()])}>Add another time</button>}
          <div className="grid grid-3">
            <Field label="Format"><select className="select" value={mode} onChange={(e) => setMode(e.target.value)}>{Object.entries(MODE_LABEL).map(([id, l]) => <option key={id} value={id}>{l}</option>)}</select></Field>
            <Field label="Length (min)"><input className="input num" type="number" min={10} max={480} value={duration} onChange={(e) => setDuration(e.target.value)} /></Field>
            <Field label="Link or address"><input className="input" value={details} onChange={(e) => setDetails(e.target.value)} maxLength={500} /></Field>
          </div>
        </div>
      )}
      {error && <Alert tone="danger">{error}</Alert>}
      <div className="row-between">
        <label className="row small" style={{ gap: 6 }}><input type="checkbox" checked={email} onChange={(e) => setEmail(e.target.checked)} /><Mail size={13} />Also email the candidate</label>
        <button className="btn btn-primary" onClick={send} disabled={!!busy}>{busy === "send" ? <Spinner /> : <Send size={14} />}Send</button>
      </div>
      {aiAssisted && <p className="xs dim">Started from an AI draft. You are sending it; it is marked as AI-assisted in the conversation and audit log.</p>}
    </div>
  );
}

const BackLink = ({ href }) => <a className="breadcrumb back-link" href={href}><ArrowLeft size={14} />All conversations</a>;

export function HRInbox({ query = "" }) {
  const params = new URLSearchParams(query);
  const conversationId = params.get("c");
  const candidateId = params.get("candidate");
  const list = useAsync(() => getInbox(), []);
  usePolling(list.reload);
  if (list.loading && !list.data) return <PageLoading />;
  if (list.error) return <ErrorState error={list.error} onRetry={list.reload} />;
  const items = list.data.conversations;
  const existing = candidateId ? items.find((c) => c.candidate_id === candidateId) : null;
  const selectedId = conversationId || existing?.conversation_id || (!candidateId ? items[0]?.conversation_id : null);

  return (
    <div className="page">
      <PageHeader title="Inbox" subtitle="Conversations with candidates about their applications. Only the job's hiring team and company admins see them." />
      <div className={`master-detail inbox-layout ${conversationId || candidateId ? "has-selection" : "no-selection"}`}>
        <ConversationList items={items} selectedId={selectedId} hrefFor={hrHref} emptyText="Open a candidate and choose Message to start one." />
        {selectedId ? <div className="stack-sm"><BackLink href="#/inbox" /><HRThread key={selectedId} id={selectedId} onChange={list.reload} /></div>
          : candidateId ? <Card title="New conversation"><Composer candidateId={candidateId} onSent={async (id) => { await list.reload(); window.location.hash = `/inbox?c=${id}`; }} /></Card>
          : null}
      </div>
    </div>
  );
}

function HRThread({ id, onChange }) {
  const { data, error, reload } = useAsync(() => getConversation(id), [id]);
  usePolling(reload);
  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (!data) return <Card><LoadingBlock /></Card>;
  return (
    <Card title={<a href={`#/candidates/${data.candidate_id}`}>{data.candidate_name}</a>} subtitle={`${data.job_title} · ${data.candidate_email}`}>
      <div className="thread">{data.messages.map((m) => <MessageBubble key={m.message_id} m={m} mine={m.sender_type !== "CANDIDATE"} />)}</div>
      <hr className="divider" />
      <Composer candidateId={data.candidate_id} conversationId={id} onSent={async () => { await reload(); await onChange(); }} />
    </Card>
  );
}

export function CandidateInbox({ query = "", onRead }) {
  const conversationId = new URLSearchParams(query).get("c");
  const list = useAsync(() => getMyInbox(), []);
  usePolling(list.reload);
  if (list.loading && !list.data) return <PageLoading />;
  if (list.error) return <ErrorState error={list.error} onRetry={list.reload} />;
  const items = list.data.conversations;
  const selectedId = conversationId || items[0]?.conversation_id;
  return (
    <div className="page">
      <PageHeader title="Messages" subtitle="Messages from hiring teams about your applications, including interview invites and status updates." />
      <div className={`master-detail inbox-layout ${conversationId ? "has-selection" : "no-selection"}`}>
        <ConversationList forCandidate items={items} selectedId={selectedId} hrefFor={candidateHref} emptyText="When a hiring team writes to you, it shows up here." />
        {selectedId && <div className="stack-sm"><BackLink href="#/messages" /><CandidateThread key={selectedId} id={selectedId} onChange={async () => { await list.reload(); onRead?.(); }} /></div>}
      </div>
    </div>
  );
}

function CandidateThread({ id, onChange }) {
  const toast = useToast();
  const { data, error, reload } = useAsync(() => getMyConversation(id), [id]);
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  usePolling(reload);
  useEffect(() => { if (data) onChange(); }, [data?.conversation_id]); // eslint-disable-line react-hooks/exhaustive-deps
  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (!data) return <Card><LoadingBlock /></Card>;

  const reply = async () => {
    if (!body.trim()) return;
    setBusy(true);
    try { await replyAsCandidate(id, body); setBody(""); await reload(); await onChange(); }
    catch (err) { toast(err.message, "error"); } finally { setBusy(false); }
  };
  const respond = async (m, slot) => {
    try {
      await respondToInterview(id, { message_id: m.message_id, accept: !!slot, slot: slot || undefined });
      toast(slot ? `Interview confirmed for ${fmtDateTime(slot)}.` : "We let the hiring team know none of the times work.");
      await reload();
    } catch (err) { toast(err.message, "error"); }
  };
  return (
    <Card title={`${data.job_title} · ${data.company_name}`} subtitle={data.subject}>
      <div className="thread">{data.messages.map((m) => <MessageBubble key={m.message_id} m={m} mine={m.sender_type === "CANDIDATE"} onRespond={respond} />)}</div>
      <hr className="divider" />
      <div className="stack">
        <textarea className="textarea" rows={4} value={body} onChange={(e) => setBody(e.target.value)} maxLength={8000} aria-label="Reply" placeholder="Write a reply" />
        <div className="row" style={{ justifyContent: "flex-end" }}><button className="btn btn-primary" onClick={reply} disabled={busy || !body.trim()}>{busy ? <Spinner /> : <Send size={14} />}Reply</button></div>
      </div>
    </Card>
  );
}
