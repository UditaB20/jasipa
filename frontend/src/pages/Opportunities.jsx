import { useState } from "react";
import { Bookmark, BookmarkCheck, Briefcase, ChevronDown, Search, Sparkles } from "lucide-react";
import { applyCandidateJob, getOpportunities, getRecommendations, saveJob, unsaveJob } from "../services/api";
import { formatSalary } from "../lib/format";
import { Alert, Badge, Card, EmptyState, ErrorState, Field, PageHeader, PageLoading, Spinner, Tabs, initials, useAsync, useToast } from "../components/ui";

const BAND_TONE = { STRONG: "success", GOOD: "accent", PARTIAL: "warning", STRETCH: "" };
const MODES = { ONSITE: "On-site", HYBRID: "Hybrid", REMOTE: "Remote" };
const TYPES = { FULL_TIME: "Full-time", PART_TIME: "Part-time", CONTRACT: "Contract", INTERNSHIP: "Internship" };
const NO_FILTERS = { q: "", location: "", work_mode: "", employment_type: "", company_id: "", skill: "", max_experience: "", sort: "relevance" };

export default function Opportunities({ profile, onChange }) {
  const [tab, setTab] = useState(profile.has_resume ? "recommended" : "all");
  return (
    <div className="page page-narrow">
      <PageHeader title="Opportunities" subtitle="Open roles from every company on JASIPA. Each application goes only to that company's hiring team." />
      {!profile.has_resume && <div className="mb-16"><Alert tone="info" action={<a className="btn btn-secondary btn-sm" href="#/profile">Upload resume</a>}>Upload your resume to apply and to see how well you match each role.</Alert></div>}
      <Tabs active={tab} onChange={setTab} tabs={[{ id: "recommended", label: "Recommended for you" }, { id: "all", label: "All jobs" }, { id: "saved", label: "Saved" }]} />
      {tab === "recommended" ? <Recommended onChange={onChange} /> : <SearchJobs key={tab} savedOnly={tab === "saved"} onChange={onChange} />}
    </div>
  );
}

function Recommended({ onChange }) {
  const { data, loading, error, reload } = useAsync(() => getRecommendations(10), []);
  if (loading && !data) return <PageLoading />;
  if (error) return <ErrorState error={error} onRetry={reload} />;
  if (!data.has_resume) return <Card><EmptyState icon={Sparkles} title="Recommendations need your resume" action={<a className="btn btn-primary" href="#/profile">Upload resume</a>}>We rank roles by how well your resume matches them.</EmptyState></Card>;
  if (!data.results.length) return <Card><EmptyState icon={Sparkles} title="No new recommendations">You have applied to every role that matches your resume. Check All jobs for more.</EmptyState></Card>;
  return (
    <div className="stack">
      <Alert tone="info">{data.notice}</Alert>
      {data.results.map((job, i) => <JobCard key={job.jd_id} job={job} expanded={i === 0} onChanged={async () => { await reload(); await onChange(); }} />)}
    </div>
  );
}

function SearchJobs({ savedOnly, onChange }) {
  const [filters, setFilters] = useState(NO_FILTERS);
  const [applied, setApplied] = useState(NO_FILTERS);
  const { data, loading, error, reload } = useAsync(() => getOpportunities({ ...applied, saved_only: savedOnly || "" }), [JSON.stringify(applied), savedOnly]);
  const set = (key) => (e) => {
    const next = { ...filters, [key]: e.target.value };
    setFilters(next);
    if (key !== "q") setApplied(next);
  };
  const submit = (e) => { e.preventDefault(); setApplied(filters); };
  const clear = () => { setFilters(NO_FILTERS); setApplied(NO_FILTERS); };
  const facets = data?.facets;
  const active = Object.entries(applied).some(([k, v]) => k !== "sort" && v);

  return (
    <div className="stack">
      <Card>
        <form className="stack" onSubmit={submit} role="search">
          <div className="row" style={{ gap: 8 }}>
            <div className="input-icon" style={{ flex: 1 }}><Search size={15} /><input className="input" placeholder="Search title, skill, company or keyword" value={filters.q} onChange={set("q")} aria-label="Search jobs" /></div>
            <button className="btn btn-primary" type="submit">Search</button>
          </div>
          {facets && (
            <div className="grid grid-4">
              <Field label="Location"><select className="select" value={filters.location} onChange={set("location")}><option value="">Any</option>{facets.locations.map((l) => <option key={l}>{l}</option>)}</select></Field>
              <Field label="Work mode"><select className="select" value={filters.work_mode} onChange={set("work_mode")}><option value="">Any</option>{facets.work_modes.map((m) => <option key={m} value={m}>{MODES[m] || m}</option>)}</select></Field>
              <Field label="Job type"><select className="select" value={filters.employment_type} onChange={set("employment_type")}><option value="">Any</option>{facets.employment_types.map((m) => <option key={m} value={m}>{TYPES[m] || m}</option>)}</select></Field>
              <Field label="Company"><select className="select" value={filters.company_id} onChange={set("company_id")}><option value="">Any</option>{facets.companies.map((c) => <option key={c.company_id} value={c.company_id}>{c.name}</option>)}</select></Field>
              <Field label="Skill"><select className="select" value={filters.skill} onChange={set("skill")}><option value="">Any</option>{facets.skills.map((s) => <option key={s}>{s}</option>)}</select></Field>
              <Field label="My experience"><select className="select" value={filters.max_experience} onChange={set("max_experience")}><option value="">Any</option>{[0, 1, 2, 3, 5, 8].map((y) => <option key={y} value={y}>{y === 0 ? "Fresher" : `${y} years`}</option>)}</select></Field>
              <Field label="Sort by"><select className="select" value={filters.sort} onChange={set("sort")}><option value="relevance">Best match</option><option value="newest">Newest</option><option value="salary">Salary</option></select></Field>
              <div style={{ alignSelf: "end" }}>{active && <button type="button" className="btn btn-ghost btn-sm" onClick={clear}>Clear filters</button>}</div>
            </div>
          )}
        </form>
      </Card>
      {loading && !data ? <PageLoading /> : error ? <ErrorState error={error} onRetry={reload} /> : (
        <>
          <p className="xs dim">{data.total} of {data.open_jobs} open roles{savedOnly ? " saved" : ""}</p>
          {!data.results.length ? (
            <Card><EmptyState icon={Briefcase} title={savedOnly ? "No saved jobs yet" : "No roles match these filters"}>{savedOnly ? "Use the bookmark on any role to keep it here." : "Try removing a filter."}</EmptyState></Card>
          ) : data.results.map((job) => <JobCard key={job.jd_id} job={job} onChanged={async () => { await reload(); await onChange(); }} />)}
        </>
      )}
    </div>
  );
}

export function JobCard({ job, expanded = false, onChanged }) {
  const toast = useToast();
  const [busy, setBusy] = useState(null);
  const [showWhy, setShowWhy] = useState(expanded);
  const [showDesc, setShowDesc] = useState(false);
  const fit = job.fit;
  const salary = formatSalary(job);
  const meta = [job.company_name, job.location, MODES[job.work_mode], TYPES[job.employment_type], `${job.min_experience || 0}+ yrs`].filter(Boolean).join(" · ");

  const act = async (kind) => {
    setBusy(kind);
    try {
      if (kind === "apply") {
        const res = await applyCandidateJob(job.jd_id);
        toast(`Application submitted to ${job.company_name} for ${job.title}.`);
        await onChanged();
        window.location.hash = `/assessments?app=${res.application_id}`;
        return;
      }
      await (job.saved ? unsaveJob(job.jd_id) : saveJob(job.jd_id));
      toast(job.saved ? "Removed from saved jobs." : "Saved. Find it under the Saved tab.");
      await onChanged();
    } catch (err) {
      toast(err.message, "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <article className="card job-card">
      <div className="card-body">
        <div className="row-between" style={{ alignItems: "flex-start", flexWrap: "wrap" }}>
          <div className="row" style={{ alignItems: "flex-start", gap: 12, minWidth: 0, flex: "1 1 320px" }}>
            <div className="avatar" aria-hidden="true" style={{ width: 40, height: 40, borderRadius: 11, fontSize: 13 }}>{initials(job.company_name)}</div>
            <div style={{ minWidth: 0 }}>
              <h2 className="card-title" style={{ fontSize: 15.5 }}>{job.title}</h2>
              <p className="card-sub">{meta}</p>
            </div>
          </div>
          <div className="row">
            <button className="btn btn-secondary btn-sm btn-icon" onClick={() => act("save")} disabled={!!busy} aria-label={job.saved ? `Unsave ${job.title}` : `Save ${job.title}`} title={job.saved ? "Saved" : "Save"}
              style={job.saved ? { color: "var(--accent)", borderColor: "var(--accent)" } : undefined}>
              {job.saved ? <BookmarkCheck size={15} /> : <Bookmark size={15} />}
            </button>
            {job.applied ? <a href={`#/overview?app=${job.application_id}`}><Badge tone="success" dot>Applied</Badge></a> : (
              <button className="btn btn-primary btn-sm" disabled={!!busy || (fit && !fit.available)} onClick={() => act("apply")}>{busy === "apply" && <Spinner />}Apply</button>)}
          </div>
        </div>

        <div className="row wrap mt-16" style={{ gap: 8 }}>
          {fit?.available && (
            <span className="row" style={{ gap: 8 }}>
              <span className={`match-meter ${BAND_TONE[fit.band] || ""}`} aria-hidden="true"><span className="track"><span className="fill" style={{ width: `${fit.score}%` }} /></span></span>
              <Badge tone={BAND_TONE[fit.band]}><Sparkles size={12} />{fit.band_label} · {fit.score}%</Badge>
            </span>
          )}
          {salary && <span className="chip">{salary}</span>}
        </div>

        <p className="small muted mt-12" style={{ whiteSpace: "pre-wrap" }}>{showDesc ? job.description : job.description.split("\n")[0]}</p>
        {!fit?.available && <div className="chips mt-8">{job.required_skills.map((s) => <span key={s} className="chip">{s}</span>)}</div>}

        {(fit?.available || job.description.includes("\n")) && (
          <div className="row wrap mt-12" style={{ gap: 16 }}>
            {fit?.available && <button className="link-btn small" onClick={() => setShowWhy(!showWhy)} aria-expanded={showWhy}>{showWhy ? "Hide why" : "Why this matches"}<ChevronDown size={14} style={{ transform: showWhy ? "rotate(180deg)" : "none", transition: "transform .15s" }} /></button>}
            {job.description.includes("\n") && <button className="link-btn small" onClick={() => setShowDesc(!showDesc)}>{showDesc ? "Show less" : "Full description"}</button>}
          </div>
        )}
        {fit?.available && showWhy && (
          <div className="inset mt-12">
            <p className="small" style={{ fontWeight: 600 }}>{fit.summary}</p>
            <div className="grid grid-2 mt-12" style={{ gap: 12 }}>
              {fit.strengths.length > 0 && <div><div className="section-title" style={{ color: "var(--success-text)" }}>Strengths</div><ul className="list">{fit.strengths.map((x) => <li key={x}>{x}</li>)}</ul></div>}
              {fit.gaps.length > 0 && <div><div className="section-title" style={{ color: "var(--warning-text)" }}>Skill gaps</div><ul className="list">{fit.gaps.map((x) => <li key={x}>{x}</li>)}</ul></div>}
            </div>
            <div className="chips mt-12">
              {fit.matched_skills.map((x) => <span key={x} className="chip chip-success">{x}</span>)}
              {fit.missing_skills.map((x) => <span key={x} className="chip chip-danger">{x}</span>)}
            </div>
          </div>
        )}
      </div>
    </article>
  );
}
