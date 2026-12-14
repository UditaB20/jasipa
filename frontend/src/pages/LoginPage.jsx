import { useState } from "react";
import { ArrowRight, Building2, MessagesSquare, ShieldCheck, Sparkles } from "lucide-react";
import { login, register, registerCompany } from "../services/api";
import { Alert, BrandMark, Field, Spinner } from "../components/ui";

const POINTS = [
  { icon: Building2, title: "Private company workspaces", text: "Each application goes only to the company that posted the job." },
  { icon: Sparkles, title: "Matches you can read", text: "Candidates see why a role fits: strengths and gaps, never a black box." },
  { icon: ShieldCheck, title: "People decide, the audit log remembers", text: "AI evidence supports the reviewer. Every step is tamper-evident." },
  { icon: MessagesSquare, title: "One conversation per application", text: "Interview invites, updates and replies in a single thread." },
];
const TITLES = { signin: ["Welcome back", "Sign in to your workspace or candidate portal."], register: ["Find your next role", "Create a candidate account to apply and track every application."], company: ["Start hiring on JASIPA", "Create a private workspace for your company and invite your team."] };

const DEMO_ACCOUNTS = [
  { label: "HR lead · JASIPA Labs", email: "hr@jasipa.ai", password: "admin123" },
  { label: "Second reviewer · JASIPA Labs", email: "reviewer@jasipa.ai", password: "reviewer123" },
  { label: "Recruiter · JASIPA Labs", email: "recruiter@jasipa.ai", password: "admin123" },
  { label: "Admin · Northwind Analytics", email: "admin@northwind.example", password: "northwind123" },
  { label: "Candidate (demo login)", email: "student@jasipa.ai", password: "student123" },
  { label: "Second candidate (demo)", email: "candidate@jasipa.ai", password: "candidate123" },
];

export default function LoginPage({ onLogin, sessionExpired }) {
  const [mode, setMode] = useState("signin");
  const [form, setForm] = useState({ name: "", email: "", password: "", company_name: "" });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

  const submit = async (e) => {
    e.preventDefault();
    setError(null);
    if (mode !== "signin" && form.password.length < 8) {
      setError("Use a password with at least 8 characters.");
      return;
    }
    setBusy(true);
    try {
      const { company_name, ...person } = form;
      const session = mode === "signin" ? await login(form.email, form.password)
        : mode === "company" ? await registerCompany({ ...person, company_name }) : await register(person);
      onLogin(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth">
      <aside className="auth-panel" aria-hidden="true">
        <div className="brand"><BrandMark /><div><div className="brand-name">JASIPA</div><div className="brand-sub">Evidence-led hiring</div></div></div>
        <div>
          <h2 className="auth-headline">Hiring decisions, <em>backed by evidence.</em></h2>
          <p className="auth-lead">Screen, assess and talk to candidates in one place. AI does the groundwork; your team makes the call.</p>
          <ul className="auth-points">
            {POINTS.map(({ icon: Icon, title, text }) => (
              <li key={title}><span className="pt-icon"><Icon size={16} /></span><span><strong>{title}</strong>{text}</span></li>
            ))}
          </ul>
        </div>
        <div className="auth-foot">Bias-checked evaluations · Human decisions · Hash-chained audit trail</div>
      </aside>
      <main className="auth-main">
      <div className="auth-inner">
        <div className="auth-mobile-brand row" style={{ gap: 10 }}>
          <BrandMark />
          <div>
            <div className="brand-name">JASIPA</div>
            <div className="brand-sub">Evidence-led hiring</div>
          </div>
        </div>
        <div className="mb-24">
          <h1 className="auth-title">{TITLES[mode][0]}</h1>
          <p className="muted mt-4">{TITLES[mode][1]}</p>
        </div>
        <div className="card auth-card">
          <div className="segmented" role="tablist" aria-label="Account">
            {[["signin", "Sign in"], ["register", "I'm a candidate"], ["company", "I'm hiring"]].map(([id, label]) => (
              <button key={id} type="button" role="tab" aria-selected={mode === id} className={mode === id ? "active" : ""}
                onClick={() => { setMode(id); setError(null); }}>{label}</button>
            ))}
          </div>
          {sessionExpired && !error && <div className="mb-16"><Alert tone="warning">Your session expired. Sign in again to continue.</Alert></div>}
          {error && <div className="mb-16"><Alert tone="danger">{error}</Alert></div>}
          <form onSubmit={submit} className="stack" noValidate={false}>
            {mode === "company" && (
              <Field label="Company name" hint="Creates a private workspace. You become its admin and can invite your team.">
                <input className="input" value={form.company_name} onChange={set("company_name")} required minLength={2} autoComplete="organization" />
              </Field>
            )}
            {mode !== "signin" && (
              <Field label="Full name">
                <input className="input" value={form.name} onChange={set("name")} required minLength={2} autoComplete="name" />
              </Field>
            )}
            <Field label="Email">
              <input className="input" type="email" value={form.email} onChange={set("email")} required autoComplete="email" />
            </Field>
            <Field label="Password" hint={mode !== "signin" ? "At least 8 characters." : undefined}>
              <input className="input" type="password" value={form.password} onChange={set("password")} required
                autoComplete={mode === "signin" ? "current-password" : "new-password"} />
            </Field>
            <button className="btn btn-primary btn-block" type="submit" disabled={busy} style={{ height: 40 }}>
              {busy ? <Spinner /> : null}
              {mode === "signin" ? "Sign in" : mode === "company" ? "Create company workspace" : "Create account"}
              {!busy && <ArrowRight size={15} />}
            </button>
          </form>
          {mode === "register" && (
            <p className="xs dim mt-16">Recruiters review every application. Automated scores support their review but never make the decision.</p>
          )}
        </div>

        {import.meta.env.DEV && mode === "signin" && (
          <div style={{ marginTop: 16 }}>
            <div className="xs dim" style={{ marginBottom: 8 }}>Demo accounts (development build only)</div>
            <div className="demo-accounts">
              {DEMO_ACCOUNTS.map((a) => (
                <button key={a.email} type="button" className="demo-account" onClick={() => setForm({ ...form, email: a.email, password: a.password })}>
                  <span>{a.label}</span><span>{a.email}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
      </main>
    </div>
  );
}
