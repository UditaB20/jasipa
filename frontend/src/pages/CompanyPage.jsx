import { useState } from "react";
import { UserPlus } from "lucide-react";
import { addCompanyMember, getCompany, updateCompanyMember } from "../services/api";
import { Alert, Badge, Card, ErrorState, Field, PageHeader, PageLoading, Spinner, useAsync, useToast } from "../components/ui";

const ROLES = [
  ["COMPANY_ADMIN", "Admin", "Sees every application in the company and manages members."],
  ["RECRUITER", "Recruiter", "Creates jobs and sees applications for jobs they own or are on the team of."],
  ["REVIEWER", "Reviewer", "Reviews and signs off applications for jobs they are on the team of."],
];
const LABEL = Object.fromEntries(ROLES.map(([id, label]) => [id, label]));
const EMPTY = { name: "", email: "", role: "RECRUITER", password: "" };

export default function CompanyPage({ user }) {
  const toast = useToast();
  const { data: company, loading, error, reload } = useAsync(getCompany, []);
  const [form, setForm] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState(null);
  const isAdmin = user.company_role === "COMPANY_ADMIN";
  if (loading && !company) return <PageLoading />;
  if (error) return <ErrorState error={error} onRetry={reload} />;

  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });
  const add = async (e) => {
    e.preventDefault();
    setBusy(true);
    setFormError(null);
    try {
      await addCompanyMember(form);
      toast(`${form.name} added. Share the temporary password with them securely.`);
      setForm(EMPTY);
      await reload();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const change = async (member, patch) => {
    try { await updateCompanyMember(member.user_id, patch); toast("Member updated."); await reload(); }
    catch (err) { toast(err.message, "error"); }
  };

  return (
    <div className="page page-narrow">
      <PageHeader title={company.name} subtitle="Your company workspace. Jobs, applications, audit entries and bias statistics here are never visible to other companies." />
      <div className="stack">
        <Card title="Members" subtitle={`${company.members.length} people`} pad={false}>
          {company.members.map((m) => (
            <div key={m.user_id} className="list-item member-row">
              <div>
                <div className="cell-title">{m.name}{m.user_id === user.user_id && <span className="dim"> (you)</span>}</div>
                <div className="cell-sub">{m.email} · owns {m.owned_jobs} job{m.owned_jobs === 1 ? "" : "s"}</div>
              </div>
              <div className="row">
                {!m.is_active && <Badge tone="warning">Deactivated</Badge>}
                {isAdmin ? (
                  <>
                    <select className="select" style={{ width: 140 }} value={m.role} aria-label={`Role for ${m.name}`} onChange={(e) => change(m, { role: e.target.value })}>
                      {ROLES.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                    </select>
                    {m.user_id !== user.user_id && (
                      <button className="btn btn-secondary btn-sm" onClick={() => change(m, { is_active: !m.is_active })}>{m.is_active ? "Deactivate" : "Reactivate"}</button>
                    )}
                  </>
                ) : <Badge>{LABEL[m.role] || m.role}</Badge>}
              </div>
            </div>
          ))}
        </Card>

        {isAdmin ? (
          <Card title="Add a member" subtitle="They sign in with this email and temporary password.">
            <form className="stack" onSubmit={add}>
              <div className="form-grid">
                <Field label="Full name"><input className="input" value={form.name} onChange={set("name")} required minLength={2} /></Field>
                <Field label="Work email"><input className="input" type="email" value={form.email} onChange={set("email")} required /></Field>
                <Field label="Role" hint={ROLES.find(([id]) => id === form.role)?.[2]}>
                  <select className="select" value={form.role} onChange={set("role")}>{ROLES.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
                </Field>
                <Field label="Temporary password" hint="At least 8 characters."><input className="input" type="password" value={form.password} onChange={set("password")} required minLength={8} autoComplete="new-password" /></Field>
              </div>
              {formError && <Alert tone="danger">{formError}</Alert>}
              <div className="row" style={{ justifyContent: "flex-end" }}>
                <button className="btn btn-primary" disabled={busy}>{busy ? <Spinner /> : <UserPlus size={14} />}Add member</button>
              </div>
            </form>
          </Card>
        ) : <Alert tone="info">Only company admins can add members or change roles.</Alert>}

        <Card title="How applications are routed">
          <ul className="small" style={{ paddingLeft: 18, margin: 0 }}>
            <li>An application goes only to the company that posted the job.</li>
            <li>Inside the company, the job's owner, its hiring team and company admins can see it. Set the team on each job's Hiring team tab.</li>
            <li>Two-reviewer sign-offs must come from people who can see the application.</li>
          </ul>
        </Card>
      </div>
    </div>
  );
}
