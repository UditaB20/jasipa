import { useEffect, useState } from "react";
import { Briefcase, Plus, RefreshCw, Trash2 } from "lucide-react";
import { createJob, getCompany, getJobPipeline, getJobRubric, getJobTeam, getJobs, getQuestionSet, getRubricVersions, regenerateQuestionSet, updateJobRubric, updateJobStatus, updateJobTeam } from "../services/api";
import { formatSalary } from "../lib/format";
import { Alert, Badge, BiasBadge, Card, Drawer, EmptyState, ErrorState, Field, LoadingBlock, PageHeader, PageLoading, RecommendationBadge, Spinner, Tabs, fmtDate, fmtDateTime, useAsync, useToast } from "../components/ui";

export default function JobDescriptions() {
  const { data: jobs, loading, error, reload } = useAsync(getJobs, []);
  const [chosen, setSelected] = useState(null);
  const [creating, setCreating] = useState(false);
  const selected = jobs?.some((j) => j.jd_id === chosen) ? chosen : jobs?.[0]?.jd_id;

  if (loading && !jobs) return <PageLoading />;
  if (error) return <ErrorState error={error} onRetry={reload} />;
  const job = jobs.find((j) => j.jd_id === selected);
  const pick = (id) => {
    setSelected(id);
    // On phones the detail sits below the list; bring it into view.
    if (window.matchMedia?.("(max-width: 860px)").matches) setTimeout(() => document.getElementById("job-detail")?.scrollIntoView({ behavior: "smooth" }), 0);
  };

  return (
    <div className="page">
      <PageHeader title="Jobs" subtitle="Each job has a versioned scoring rubric and a generated assessment that every applicant receives."
        actions={<button className="btn btn-primary" onClick={() => setCreating(true)}><Plus size={15} />New job</button>} />
      {jobs.length === 0 ? (
        <Card><EmptyState icon={Briefcase} title="No jobs yet" action={<button className="btn btn-primary" onClick={() => setCreating(true)}>Create a job</button>}>
          Creating a job generates its scoring rubric automatically.
        </EmptyState></Card>
      ) : (
        <div className="master-detail">
          <Card pad={false}>
            {jobs.map((j) => (
              <div key={j.jd_id} className={`list-item clickable ${j.jd_id === selected ? "selected" : ""}`} onClick={() => pick(j.jd_id)}
                role="button" tabIndex={0} aria-pressed={j.jd_id === selected} onKeyDown={(e) => e.key === "Enter" && pick(j.jd_id)}>
                <div><div className="cell-title">{j.title}</div><div className="cell-sub">{j.department} · rubric v{j.rubric_version}</div></div>
                {j.status === "CLOSED" && <Badge>Closed</Badge>}
              </div>
            ))}
          </Card>
          <div id="job-detail" style={{ scrollMarginTop: 72 }}>{job && <JobDetail key={job.jd_id} job={job} onChanged={reload} />}</div>
        </div>
      )}
      {creating && <CreateJobDrawer onClose={() => setCreating(false)} onCreated={async (j) => { setCreating(false); await reload(); setSelected(j.jd_id); }} />}
    </div>
  );
}

function JobDetail({ job, onChanged }) {
  const toast = useToast();
  const [tab, setTab] = useState("overview");
  const [busy, setBusy] = useState(false);
  const closed = job.status === "CLOSED";
  const toggle = async () => {
    setBusy(true);
    try { await updateJobStatus(job.jd_id, closed ? "OPEN" : "CLOSED"); toast(closed ? "Job reopened to new applications." : "Job closed. Existing applications continue."); await onChanged(); }
    catch (err) { toast(err.message, "error"); } finally { setBusy(false); }
  };
  return (
    <div>
      <Card>
        <div className="row-between" style={{ alignItems: "flex-start", flexWrap: "wrap" }}>
          <div style={{ minWidth: 0, flex: "1 1 260px" }}>
            <div className="row wrap" style={{ gap: 10 }}><h2 style={{ fontSize: 19, letterSpacing: "-0.02em" }}>{job.title}</h2><Badge tone={closed ? "" : "success"} dot>{closed ? "Closed" : "Open"}</Badge></div>
            <p className="small dim mt-4">{job.department} · {job.min_experience}+ years · created {fmtDate(job.created_at)}</p>
          </div>
          <button className="btn btn-secondary btn-sm" onClick={toggle} disabled={busy}>{busy && <Spinner />}{closed ? "Reopen job" : "Close job"}</button>
        </div>
      </Card>
      <div className="mt-16">
        <Tabs active={tab} onChange={setTab} tabs={[{ id: "overview", label: "Overview" }, { id: "pipeline", label: "Pipeline" }, { id: "team", label: "Hiring team" }, { id: "rubric", label: "Scoring rubric" }, { id: "assessment", label: "Assessment" }]} />
        {tab === "team" && <TeamEditor job={job} />}
        {tab === "pipeline" && <PipelineBoard job={job} />}
        {tab === "overview" && (
          <Card>
            <p className="small" style={{ whiteSpace: "pre-wrap" }}>{job.description}</p>
            <hr className="divider" />
            <dl className="kv">
              <dt>Required skills</dt><dd><div className="chips">{job.required_skills.map((s) => <span key={s} className="chip">{s}</span>)}</div></dd>
              <dt>Preferred skills</dt><dd><div className="chips">{(job.preferred_skills || []).map((s) => <span key={s} className="chip">{s}</span>)}{!job.preferred_skills?.length && <span className="dim">None</span>}</div></dd>
              <dt>Education</dt><dd>{job.education_requirement || "—"}</dd>
              <dt>Listing</dt><dd>{[job.location, { ONSITE: "On-site", HYBRID: "Hybrid", REMOTE: "Remote" }[job.work_mode], { FULL_TIME: "Full-time", PART_TIME: "Part-time", CONTRACT: "Contract", INTERNSHIP: "Internship" }[job.employment_type], formatSalary(job)].filter(Boolean).join(" · ") || "No location or salary set"}</dd>
            </dl>
          </Card>
        )}
        {tab === "rubric" && <RubricEditor job={job} onSaved={onChanged} />}
        {tab === "assessment" && <AssessmentPreview job={job} />}
      </div>
    </div>
  );
}

function PipelineBoard({ job }) {
  const { data, loading, error, reload } = useAsync(() => getJobPipeline(job.jd_id), [job.jd_id]);
  if (loading && !data) return <Card><LoadingBlock /></Card>;
  if (error) return <ErrorState error={error} onRetry={reload} />;
  return (
    <div className="stack">
      <p className="xs dim">{data.total} applicant{data.total === 1 ? "" : "s"} you can see. {data.ranking_note}</p>
      <div className="pipeline-board">
        {data.columns.map((col) => (
          <section key={col.key} className="pipeline-col" aria-label={col.label}>
            <h3><span>{col.label}</span><span className="dim">{col.count}</span></h3>
            {col.applicants.map((a, i) => (
              <a key={a.candidate_id} className="pipeline-card" href={`#/candidates/${a.candidate_id}`}>
                <div className="row-between"><span className="small" style={{ fontWeight: 600 }}>{i + 1}. {a.name}</span>
                  {a.rank_score != null && <span className="xs num" title={a.rank_basis === "panel" ? "Panel merged score" : "Resume screening score"}>{Math.round(a.rank_score)}</span>}</div>
                <div className="row wrap mt-4" style={{ gap: 4 }}>
                  {a.recommendation && <RecommendationBadge value={a.recommendation} />}
                  {a.bias_flag_status && <BiasBadge value={a.bias_flag_status} />}
                  {a.requires_two_reviewers && <Badge tone="warning">2 reviewers</Badge>}
                  {a.decision && <Badge tone={a.decision === "APPROVE" ? "success" : ""}>{a.decision === "APPROVE" ? "Approved" : "Not proceeding"}</Badge>}
                </div>
                <div className="xs dim mt-4">{a.days_in_stage != null ? `${a.days_in_stage}d in stage` : ""}{a.missing_requirements?.length ? ` · missing ${a.missing_requirements.slice(0, 2).join(", ")}` : ""}</div>
              </a>
            ))}
            {!col.count && <span className="xs dim" style={{ padding: 4 }}>None</span>}
          </section>
        ))}
      </div>
    </div>
  );
}

const ROLE_LABELS = { COMPANY_ADMIN: "Admin", RECRUITER: "Recruiter", REVIEWER: "Reviewer" };

function TeamEditor({ job }) {
  const toast = useToast();
  const { data, loading, error, reload } = useAsync(() => Promise.all([getJobTeam(job.jd_id), getCompany()]), [job.jd_id]);
  const [saving, setSaving] = useState(false);
  if (loading && !data) return <Card><LoadingBlock /></Card>;
  if (error) return <Alert tone="danger">{error.message}</Alert>;
  const [team, company] = data;
  const onTeam = new Set(team.team.map((m) => m.user_id));
  const toggle = async (member) => {
    const next = onTeam.has(member.user_id) ? [...onTeam].filter((id) => id !== member.user_id) : [...onTeam, member.user_id];
    setSaving(true);
    try { await updateJobTeam(job.jd_id, { user_ids: next }); toast("Hiring team updated."); await reload(); }
    catch (err) { toast(err.message, "error"); } finally { setSaving(false); }
  };
  return (
    <Card title="Who sees applications for this job" subtitle="Applications are routed only to this company. Inside it, the owner, the people on this team and company admins can see and decide on them." pad={false}>
      {company.members.filter((m) => m.is_active).map((m) => {
        const owner = team.owner?.user_id === m.user_id;
        const admin = m.role === "COMPANY_ADMIN";
        return (
          <div key={m.user_id} className="list-item">
            <div><div className="cell-title">{m.name}</div><div className="cell-sub">{m.email} · {ROLE_LABELS[m.role] || m.role}</div></div>
            {owner ? <Badge tone="accent">Owner</Badge> : admin && !onTeam.has(m.user_id) ? <Badge>Sees all (admin)</Badge> : (
              <label className="row small" style={{ gap: 6 }}>
                <input type="checkbox" checked={onTeam.has(m.user_id)} disabled={!team.can_manage || saving} onChange={() => toggle(m)} />
                On hiring team
              </label>
            )}
          </div>
        );
      })}
      {!team.can_manage && <p className="xs dim" style={{ padding: 12 }}>Only the owner, the hiring team or a company admin can change the team.</p>}
    </Card>
  );
}

function RubricEditor({ job, onSaved }) {
  const toast = useToast();
  const { data, loading, error, reload } = useAsync(() => Promise.all([getJobRubric(job.jd_id), getRubricVersions(job.jd_id)]), [job.jd_id, job.rubric_version]);
  const [form, setForm] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);

  useEffect(() => {
    if (!data) return;
    const [rubric] = data;
    const t = rubric.criteria?.technical_scoring || {};
    setForm({
      resume: Math.round(rubric.resume_weight * 100), skill: Math.round(rubric.skill_weight * 100), culture: Math.round(rubric.culture_weight * 100),
      mcq: t.mcq_weight ?? 30, coding: t.coding_weight ?? 40, short: t.short_answer_weight ?? 30, threshold: t.passing_threshold ?? 70,
      competencies: (rubric.criteria?.behavioral_scoring?.competencies || []).map((c) => ({ ...c })),
    });
  }, [data]);

  if (loading && !data) return <Card><LoadingBlock /></Card>;
  if (error) return <Alert tone="danger">{error.message}</Alert>;
  if (!form) return null;
  const [rubric, versions] = data;
  const topSum = form.resume + form.skill + form.culture;
  const techSum = form.mcq + form.coding + form.short;
  const compSum = form.competencies.reduce((s, c) => s + Number(c.max_points || 0), 0);
  const problems = [
    topSum !== 100 && `Stage weights add up to ${topSum}%, not 100%.`,
    techSum !== 100 && `Technical question weights add up to ${techSum}%, not 100%.`,
    Math.round(compSum) !== 100 && `Competency points add up to ${compSum}, not 100.`,
    form.competencies.some((c) => !c.competency?.trim()) && "Every competency needs a name.",
  ].filter(Boolean);
  const num = (key) => (e) => setForm({ ...form, [key]: Math.max(0, Math.min(100, Number(e.target.value) || 0)) });
  const setComp = (i, key, value) => setForm({ ...form, competencies: form.competencies.map((c, j) => (j === i ? { ...c, [key]: value } : c)) });

  const save = async () => {
    setSaving(true);
    setSaveError(null);
    const criteria = { ...rubric.criteria,
      technical_scoring: { ...rubric.criteria.technical_scoring, mcq_weight: form.mcq, coding_weight: form.coding, short_answer_weight: form.short, passing_threshold: form.threshold },
      behavioral_scoring: { ...rubric.criteria.behavioral_scoring, competencies: form.competencies.map((c) => ({ ...c, competency: c.competency.trim(), max_points: Number(c.max_points) })) } };
    try {
      const saved = await updateJobRubric(job.jd_id, { resume_weight: form.resume / 100, skill_weight: form.skill / 100, culture_weight: form.culture / 100, criteria });
      toast(`Rubric saved as version ${saved.version}. New evaluations use it; past decisions keep their version.`);
      await onSaved();
      await reload();
    } catch (err) {
      setSaveError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="stack">
      <Card title={`Rubric v${rubric.version}`} subtitle="Saving creates a new version. New applicants get an assessment generated for it; current applicants keep the questions they were given.">
        <div className="stack">
          <div>
            <div className="section-title">How stages combine into the panel score</div>
            <div className="grid grid-3">
              <Field label="Resume %"><input className="input num" type="number" value={form.resume} onChange={num("resume")} /></Field>
              <Field label="Technical %"><input className="input num" type="number" value={form.skill} onChange={num("skill")} /></Field>
              <Field label="Behavioral %"><input className="input num" type="number" value={form.culture} onChange={num("culture")} /></Field>
            </div>
          </div>
          <div>
            <div className="section-title">Technical assessment weighting</div>
            <div className="grid grid-4">
              <Field label="Multiple choice %"><input className="input num" type="number" value={form.mcq} onChange={num("mcq")} /></Field>
              <Field label="Coding %"><input className="input num" type="number" value={form.coding} onChange={num("coding")} /></Field>
              <Field label="Written %"><input className="input num" type="number" value={form.short} onChange={num("short")} /></Field>
              <Field label="Target score"><input className="input num" type="number" value={form.threshold} onChange={num("threshold")} /></Field>
            </div>
            <p className="xs dim mt-8">Weights are applied to the question types present in the assessment and rescaled if a type is absent.</p>
          </div>
          <div>
            <div className="row-between"><div className="section-title">Behavioral competencies (points)</div>
              <button className="btn btn-ghost btn-sm" onClick={() => setForm({ ...form, competencies: [...form.competencies, { competency: "", description: "", max_points: 0 }] })}><Plus size={13} />Add</button></div>
            <div className="stack-sm">
              {form.competencies.map((c, i) => (
                <div key={i} className="row wrap" style={{ alignItems: "flex-start" }}>
                  <input className="input" style={{ flex: "1 1 160px" }} value={c.competency} placeholder="Competency" onChange={(e) => setComp(i, "competency", e.target.value)} aria-label="Competency name" />
                  <input className="input" style={{ flex: "3 1 240px" }} value={c.description || ""} placeholder="What good evidence looks like" onChange={(e) => setComp(i, "description", e.target.value)} aria-label="Competency description" />
                  <input className="input num" style={{ width: 80 }} type="number" value={c.max_points} onChange={(e) => setComp(i, "max_points", Number(e.target.value) || 0)} aria-label="Points" />
                  <button className="btn btn-ghost btn-sm" style={{ height: 36 }} onClick={() => setForm({ ...form, competencies: form.competencies.filter((_, j) => j !== i) })} aria-label="Remove competency"><Trash2 size={14} /></button>
                </div>
              ))}
            </div>
          </div>
          {problems.length > 0 && <Alert tone="warning">{problems.join(" ")}</Alert>}
          {saveError && <Alert tone="danger">{saveError}</Alert>}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn btn-primary" disabled={saving || problems.length > 0} onClick={save}>{saving && <Spinner />}Save as new version</button>
          </div>
        </div>
      </Card>
      <Card title="Version history" pad={false}>
        {versions.slice().reverse().map((v) => (
          <div key={v.rubric_id} className="list-item">
            <span className="small">v{v.version}{v.version === job.rubric_version && <Badge tone="accent">active</Badge>}</span>
            <span className="xs dim num">{Math.round(v.resume_weight * 100)} / {Math.round(v.skill_weight * 100)} / {Math.round(v.culture_weight * 100)} · {fmtDateTime(v.created_at)}</span>
          </div>
        ))}
      </Card>
    </div>
  );
}

function AssessmentPreview({ job }) {
  const toast = useToast();
  const { data: loaded, loading, error, reload } = useAsync(() => getQuestionSet(job.jd_id), [job.jd_id, job.rubric_version]);
  const [fresh, setFresh] = useState(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState(null);
  const data = fresh && loaded && fresh.question_set_id !== loaded.question_set_id && fresh.created_at >= loaded.created_at ? fresh : loaded;

  const regenerate = async () => {
    if (!window.confirm("Generate a new assessment for future applicants? Candidates who already started keep their original questions.")) return;
    setBusy(true);
    setFailure(null);
    try {
      const result = await regenerateQuestionSet(job.jd_id);
      setFresh(result);
      toast(`New assessment generated: ${result.changed_questions} of ${result.total_questions} questions changed.`);
      await reload();
    } catch (err) {
      // 409: no different questions available; 502: generation failed. The current set is kept either way.
      setFailure(err.message);
      toast("The assessment was not regenerated.", "error");
    } finally {
      setBusy(false);
    }
  };
  if (loading && !data) return <Card><LoadingBlock rows={6} /></Card>;
  if (error) return <Alert tone="danger">{error.message}</Alert>;
  return (
    <Card title="Generated assessment" subtitle={`${data.generator === "template" ? "Generated from the job's skills and rubric" : "Generated by the LLM and validated"} · ${fmtDateTime(data.created_at)}`}
      actions={<button className="btn btn-secondary btn-sm" onClick={regenerate} disabled={busy}>{busy ? <Spinner /> : <RefreshCw size={13} />}{busy ? "Generating" : "Regenerate"}</button>}>
      <div className="stack">
        {failure && <Alert tone="danger" title="Regeneration failed — the current assessment is unchanged">{failure}</Alert>}
        {data.generation_notes?.length > 0 && <Alert tone="info">{data.generation_notes.join(" ")}</Alert>}
        <div className="section-title">Technical ({data.technical_questions.length})</div>
        {data.technical_questions.map((q) => (
          <div key={`${data.question_set_id}-${q.question_id}`} className="inset">
            <div className="row wrap"><Badge>{q.type}</Badge><span className="small dim">{q.competency_or_skill} · {q.proficiency}</span></div>
            <p className="small mt-8">{q.prompt}</p>
            {q.options && <ul className="list mt-8" style={{ listStyle: "none", paddingLeft: 0 }}>{q.options.map((o) => <li key={o} className={o.startsWith(q.correct_option) ? "text-success" : undefined}>{o}</li>)}</ul>}
            {q.coding && <p className="xs dim mt-8">{q.coding.tests.length} tests ({q.coding.tests.filter((t) => t.hidden).length} hidden) · reference solution verified in the sandbox</p>}
            {q.rubric_guideline && <p className="xs dim mt-8">Scoring guide: {q.rubric_guideline}</p>}
          </div>
        ))}
        <div className="section-title mt-8">Behavioral ({data.behavioral_questions.length})</div>
        {data.behavioral_questions.map((q) => (
          <div key={`${data.question_set_id}-${q.question_id}`} className="inset"><span className="small dim">{q.competency_or_skill}</span><p className="small mt-4">{q.prompt}</p></div>
        ))}
        <p className="xs dim">Set {data.question_set_id.slice(0, 8)} · rubric v{data.rubric_version}</p>
      </div>
    </Card>
  );
}

function CreateJobDrawer({ onClose, onCreated }) {
  const toast = useToast();
  const [form, setForm] = useState({ title: "", department: "", description: "", required: "", preferred: "", min_experience: 2, education_requirement: "",
    location: "", work_mode: "", employment_type: "FULL_TIME", salary_min: "", salary_max: "", salary_currency: "INR" });
  const [errors, setErrors] = useState({});
  const [serverError, setServerError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });
  const split = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);

  const submit = async () => {
    const next = {};
    if (form.title.trim().length < 3) next.title = "Enter a job title.";
    if (form.department.trim().length < 2) next.department = "Enter a department.";
    if (form.description.trim().length < 30) next.description = "Describe the responsibilities (at least 30 characters). Questions are generated from them.";
    if (!split(form.required).length) next.required = "List at least one required skill.";
    if (form.salary_min && form.salary_max && Number(form.salary_min) > Number(form.salary_max)) next.salary = "Minimum salary is above the maximum.";
    setErrors(next);
    if (Object.keys(next).length) return;
    setBusy(true);
    setServerError(null);
    try {
      const job = await createJob({ title: form.title.trim(), department: form.department.trim(), description: form.description.trim(),
        required_skills: split(form.required), preferred_skills: split(form.preferred), min_experience: Number(form.min_experience) || 0,
        education_requirement: form.education_requirement.trim() || undefined,
        location: form.location.trim() || undefined, work_mode: form.work_mode || undefined, employment_type: form.employment_type || undefined,
        salary_min: form.salary_min ? Number(form.salary_min) : undefined, salary_max: form.salary_max ? Number(form.salary_max) : undefined,
        salary_currency: form.salary_min || form.salary_max ? form.salary_currency : undefined });
      toast(`${job.title} created with rubric v${job.rubric_version}.`);
      onCreated(job);
    } catch (err) {
      setServerError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Drawer title="New job" onClose={onClose}
      footer={<><button className="btn btn-ghost" onClick={onClose}>Cancel</button><button className="btn btn-primary" onClick={submit} disabled={busy}>{busy && <Spinner />}Create job</button></>}>
      <div className="stack">
        {serverError && <Alert tone="danger">{serverError}</Alert>}
        <div className="form-grid">
          <Field label="Title" error={errors.title}><input className="input" value={form.title} onChange={set("title")} /></Field>
          <Field label="Department" error={errors.department}><input className="input" value={form.department} onChange={set("department")} /></Field>
          <Field className="span-2" label="Responsibilities" error={errors.description} hint="One responsibility per line works best; scenario questions are built from these.">
            <textarea className="textarea" rows={6} value={form.description} onChange={set("description")} />
          </Field>
          <Field className="span-2" label="Required skills" error={errors.required} hint="Comma separated"><input className="input" value={form.required} onChange={set("required")} /></Field>
          <Field className="span-2" label="Preferred skills" hint="Comma separated, optional"><input className="input" value={form.preferred} onChange={set("preferred")} /></Field>
          <Field label="Minimum years of experience"><input className="input num" type="number" min={0} max={40} value={form.min_experience} onChange={set("min_experience")} /></Field>
          <Field label="Education (optional)"><input className="input" value={form.education_requirement} onChange={set("education_requirement")} /></Field>
          <Field label="Location" hint="Shown to candidates; not used in scoring"><input className="input" value={form.location} onChange={set("location")} placeholder="e.g. Bengaluru" /></Field>
          <Field label="Work mode"><select className="select" value={form.work_mode} onChange={set("work_mode")}><option value="">Not specified</option><option value="ONSITE">On-site</option><option value="HYBRID">Hybrid</option><option value="REMOTE">Remote</option></select></Field>
          <Field label="Job type"><select className="select" value={form.employment_type} onChange={set("employment_type")}><option value="FULL_TIME">Full-time</option><option value="PART_TIME">Part-time</option><option value="CONTRACT">Contract</option><option value="INTERNSHIP">Internship</option></select></Field>
          <Field label="Currency"><select className="select" value={form.salary_currency} onChange={set("salary_currency")}><option>INR</option><option>USD</option><option>EUR</option><option>GBP</option></select></Field>
          <Field label="Salary from (yearly, optional)" error={errors.salary}><input className="input num" type="number" min={0} value={form.salary_min} onChange={set("salary_min")} /></Field>
          <Field label="Salary to (yearly, optional)"><input className="input num" type="number" min={0} value={form.salary_max} onChange={set("salary_max")} /></Field>
        </div>
      </div>
    </Drawer>
  );
}
