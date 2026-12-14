import { useEffect } from "react";
import { CheckCircle2, Circle, Clock, ShieldCheck } from "lucide-react";
import { getApplicationStatus } from "../services/api";
import { Alert, Card, LoadingBlock, fmtDateTime, useAsync } from "../components/ui";

const POLL_MS = 30000;
const OUTCOME_TONE = { MOVING_FORWARD: "success", NOT_SELECTED: "neutral", INFO_REQUESTED: "warning" };

export function useApplicationStatus(appId) {
  const state = useAsync(() => (appId ? getApplicationStatus(appId) : Promise.resolve(null)), [appId]);
  const { reload } = state;
  useEffect(() => {
    if (!appId) return undefined;
    // Keeps the page current while it is open; refreshes immediately when the tab becomes visible again.
    const timer = setInterval(() => { if (!document.hidden) reload(); }, POLL_MS);
    const onVisible = () => { if (!document.hidden) reload(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [appId, reload]);
  return state;
}

const ago = (days) => (days == null ? "" : days === 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`);

export default function ApplicationStatus({ appId }) {
  const { data, error } = useApplicationStatus(appId);
  if (error) return <Alert tone="danger">{error.message}</Alert>;
  if (!data) return <Card><LoadingBlock rows={3} /></Card>;
  const tone = data.status.outcome ? OUTCOME_TONE[data.status.outcome] : "info";

  return (
    <div className="stack">
      <Card title={`${data.job_title} at ${data.company_name || "the company"}`} subtitle={`Applied ${fmtDateTime(data.applied_at)} · last update ${ago(data.days_since_update)}`}>
        <Alert tone={tone === "neutral" ? "info" : tone} title={data.status.title}>
          <span style={{ whiteSpace: "pre-wrap" }}>{data.status.message}</span>
        </Alert>
        {data.next_step && <p className="small mt-12"><strong>What happens next: </strong>{data.next_step}</p>}
        <ol className="status-steps mt-16" aria-label="Application steps">
          {data.steps.map((s) => (
            <li key={s.key} className={`status-step ${s.status.toLowerCase()}`}>
              {s.status === "COMPLETED" ? <CheckCircle2 size={16} /> : s.status === "CURRENT" ? <Clock size={16} /> : <Circle size={16} />}
              <span className="small" style={{ fontWeight: s.status === "CURRENT" ? 600 : 400 }}>{s.label}</span>
              <span className="xs dim">{s.reached_at ? fmtDateTime(s.reached_at) : s.status === "UPCOMING" ? "Upcoming" : ""}</span>
            </li>
          ))}
        </ol>
      </Card>

      {data.feedback && (data.feedback.strengths.length > 0 || data.feedback.gaps.length > 0) && (
        <Card title="Feedback" subtitle={data.feedback.note}>
          <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
            {[...data.feedback.strengths, ...data.feedback.gaps].map((f) => <li key={f}>{f}</li>)}
          </ul>
        </Card>
      )}

      <Card title="How your application is handled">
        <ul className="stack-sm" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {data.assurances.map((a) => (
            <li key={a.key} className="row small" style={{ alignItems: "flex-start", gap: 8 }}>
              <ShieldCheck size={16} style={{ flexShrink: 0, color: a.done ? "var(--success-text)" : "var(--text-3)" }} aria-label={a.done ? "Done" : "Not yet"} />
              <span>{a.text}</span>
            </li>
          ))}
        </ul>
      </Card>

      <Card title="Activity" pad={false}>
        {data.events.map((e, i) => (
          <div key={`${e.stage}-${i}`} className="list-item activity-item">
            <div><div className="cell-title">{e.title}</div><div className="cell-sub" style={{ whiteSpace: "pre-wrap" }}>{e.message}</div></div>
            <span className="xs dim nowrap">{fmtDateTime(e.at)}</span>
          </div>
        ))}
      </Card>
    </div>
  );
}
