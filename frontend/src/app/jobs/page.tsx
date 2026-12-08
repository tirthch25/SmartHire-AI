"use client";
/**
 * SmartHire AI — Job Match Page
 * Automatically infers target roles from your parsed resume ("Are you looking for roles like these?"),
 * supports one-click role matching, quick role-title lookup, or pasting a specific job description.
 */
import { FormEvent, Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import AppShell from "@/components/AppShell";
import ProgressBar from "@/components/ProgressBar";
import ResumeTailorPanel from "@/components/ResumeTailorPanel";
import ScoreRing from "@/components/ScoreRing";
import TaskProgressCard from "@/components/TaskProgressCard";
import Toast from "@/components/Toast";
import { api, ApiError } from "@/lib/api";
import { readCache, writeCache } from "@/lib/cache";
import { isAbortError, pollTaskStatus } from "@/lib/polling";
import {
  fetchJobs,
  fetchResumes,
  invalidateJobsCache,
  type JobListItem,
  type ResumeListItem,
} from "@/lib/workspace";

interface Job { id: string; title: string; company?: string; description: string; created_at: string; }
interface Resume { id: string; filename: string; status: string; }
interface SuggestedRole {
  title: string;
  seniority: string;
  match_reason: string;
  required_skills: string[];
  sample_description: string;
}
interface JobSuggestions {
  resume_id: string;
  resume_filename: string;
  candidate_headline: string;
  inferred_skills: string[];
  suggestions: SuggestedRole[];
}
interface ATSResult {
  id: string; overall_score: number;
  components: {
    keyword_match: { score: number; weight: number };
    formatting: { score: number; weight: number };
    section_completeness: { score: number; weight: number };
    skills_match: { score: number; weight: number };
    experience_relevance: { score: number; weight: number };
  };
  detailed_report: {
    matched_keywords: string[]; missing_keywords: string[];
    skill_match_details: { matched: string[]; missing: string[]; };
    recommendations: string[]; strengths: string[];
  };
}

const COMPONENT_META: [string, string, string][] = [
  ["keyword_match",        "Keyword Match",        "30%"],
  ["formatting",           "Formatting",           "15%"],
  ["section_completeness", "Section Completeness", "15%"],
  ["skills_match",         "Skills Match",         "20%"],
  ["experience_relevance", "Experience Relevance", "20%"],
];

export default function JobsPage() {
  return (
    <Suspense fallback={<div style={{ minHeight: "100vh", background: "var(--bg-primary)" }} />}>
      <JobsContent />
    </Suspense>
  );
}

function JobsContent() {
  const params = useSearchParams();
  const preselectedResume = params.get("resume");

  const [jobs, setJobs] = useState<Job[]>([]);
  const [resumes, setResumes] = useState<Resume[]>([]);
  const [selectedResume, setSelectedResume] = useState(preselectedResume ?? "");
  const [selectedJob, setSelectedJob] = useState("");
  const [suggestionsData, setSuggestionsData] = useState<JobSuggestions | null>(null);
  const [loadingSuggestions, setLoadingSuggestions] = useState(false);
  const [activeSuggestionTitle, setActiveSuggestionTitle] = useState<string | null>(null);

  const [quickRoleTitle, setQuickRoleTitle] = useState("");
  const [creatingQuickRole, setCreatingQuickRole] = useState(false);
  const [jobUrl, setJobUrl] = useState("");
  const [importingUrl, setImportingUrl] = useState(false);

  const [atsResult, setAtsResult] = useState<ATSResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [taskState, setTaskState] = useState<{ progress: number; message: string }>({
    progress: 10,
    message: "Preparing analysis…",
  });
  const [saving, setSaving] = useState(false);
  const [resumesLoaded, setResumesLoaded] = useState(false);
  const [showAdd, setShowAdd] = useState(false);
  const [newJob, setNewJob] = useState({ title: "", company: "", description: "" });
  const [toast, setToast] = useState<{ msg: string; type: "success"|"error"|"info" } | null>(null);

  const pollAbortRef = useRef<AbortController | null>(null);
  const resultSectionRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;

    fetchJobs()
      .then((items: JobListItem[]) => {
        if (!active) return;
        setJobs(items);
        if (items.length > 0) {
          setSelectedJob(prev => prev || items[0].id);
        }
      })
      .catch(err => {
        if (active) setToast({ msg: err instanceof ApiError ? err.detail : "Failed to load saved jobs", type: "error" });
      });

    fetchResumes()
      .then((items: ResumeListItem[]) => {
        if (!active) return;
        const completed = items.filter((r) => r.status === "completed");
        setResumes(completed);
        if (!preselectedResume && completed.length > 0) {
          setSelectedResume(prev => prev || completed[0].id);
        }
      })
      .catch(err => {
        if (active) setToast({ msg: err instanceof ApiError ? err.detail : "Failed to load resumes", type: "error" });
      })
      .finally(() => {
        if (active) setResumesLoaded(true);
      });

    return () => {
      active = false;
      pollAbortRef.current?.abort();
    };
  }, [preselectedResume]);

  // Load AI-inferred target roles whenever the active resume changes
  useEffect(() => {
    if (!selectedResume) return;
    let active = true;
    const cacheKey = `job_suggestions:${selectedResume}`;
    const cached = readCache<JobSuggestions>(cacheKey, 10 * 60_000);

    Promise.resolve().then(() => {
      if (!active) return;
      if (cached) {
        setSuggestionsData(cached);
        setLoadingSuggestions(false);
      } else {
        setLoadingSuggestions(true);
      }
    });

    api.get<JobSuggestions>(`/job/suggestions?resume_id=${selectedResume}`)
      .then(data => {
        if (!active) return;
        setSuggestionsData(data);
        writeCache(cacheKey, data);
      })
      .catch(() => {
        // Non-fatal: manual role input and pasted JD remain available
      })
      .finally(() => {
        if (active) setLoadingSuggestions(false);
      });

    return () => {
      active = false;
    };
  }, [selectedResume]);

  // Quietly load existing ATS result when both a resume and saved job are selected
  useEffect(() => {
    if (!selectedResume || !selectedJob) return;
    let active = true;
    api.get<ATSResult>(`/ats/score/${selectedResume}?job_id=${selectedJob}`)
      .then(res => {
        if (active) setAtsResult(res);
      })
      .catch(() => {
        // Ignore 404 when this pair has not been scored yet
      });
    return () => {
      active = false;
    };
  }, [selectedResume, selectedJob]);

  async function runAnalysisForPair(resumeId: string, jobId: string) {
    pollAbortRef.current?.abort();
    const controller = new AbortController();
    pollAbortRef.current = controller;

    setLoading(true);
    setAtsResult(null);
    setTaskState({ progress: 10, message: "Queueing semantic ATS analysis…" });
    try {
      const trigger = await api.post<{ task_id: string }>("/ats/analyze", {
        resume_id: resumeId,
        job_id: jobId,
      });
      await pollTaskStatus(`/ats/status/${trigger.task_id}`, {
        signal: controller.signal,
        onProgress: (progress, message) => {
          setTaskState({
            progress: Math.max(12, progress),
            message: message || "Comparing keywords, skills, and role fit…",
          });
        },
      });
      const result = await api.get<ATSResult>(`/ats/score/${resumeId}?job_id=${jobId}`);
      setAtsResult(result);
      setTimeout(() => {
        resultSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    } catch (err) {
      if (isAbortError(err)) return;
      setToast({ msg: err instanceof Error ? err.message : "Could not complete ATS analysis", type: "error" });
    } finally {
      setLoading(false);
      setActiveSuggestionTitle(null);
    }
  }

  async function runAnalysis() {
    if (!selectedResume || !selectedJob) {
      setToast({ msg: "Select a resume and role first", type: "error" }); return;
    }
    await runAnalysisForPair(selectedResume, selectedJob);
  }

  async function matchSuggestedRole(role: SuggestedRole) {
    if (!selectedResume) {
      setToast({ msg: "Upload or select a resume first", type: "error" }); return;
    }
    setActiveSuggestionTitle(role.title);
    try {
      const existing = jobs.find(
        (j) => j.title.trim().toLowerCase() === role.title.trim().toLowerCase()
      );
      let targetJobId = existing?.id;
      if (!targetJobId) {
        const created = await api.post<Job>("/job/create", {
          title: role.title,
          description: role.sample_description,
        });
        invalidateJobsCache();
        setJobs(prev => [created, ...prev]);
        targetJobId = created.id;
      }
      setSelectedJob(targetJobId);
      await runAnalysisForPair(selectedResume, targetJobId);
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not start role match", type: "error" });
      setActiveSuggestionTitle(null);
    }
  }

  async function handleQuickRoleSubmit(e: FormEvent) {
    e.preventDefault();
    const title = quickRoleTitle.trim();
    if (title.length < 2) {
      setToast({ msg: "Enter a role title (e.g. Backend Engineer)", type: "error" }); return;
    }
    if (!selectedResume) {
      setToast({ msg: "Upload or select a resume first", type: "error" }); return;
    }

    setCreatingQuickRole(true);
    try {
      const created = await api.post<Job>("/job/quick-role", {
        title,
        resume_id: selectedResume,
      });
      invalidateJobsCache();
      setJobs(prev => [created, ...prev]);
      setSelectedJob(created.id);
      setQuickRoleTitle("");
      await runAnalysisForPair(selectedResume, created.id);
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not create role benchmark", type: "error" });
    } finally {
      setCreatingQuickRole(false);
    }
  }

  async function handleImportUrl(e: FormEvent) {
    e.preventDefault();
    const url = jobUrl.trim();
    if (!url) {
      setToast({ msg: "Paste a job posting URL first", type: "error" }); return;
    }
    setImportingUrl(true);
    try {
      const imported = await api.post<{
        title: string;
        company?: string | null;
        description: string;
        source_url: string;
      }>("/job/import-url", { url });

      const created = await api.post<Job>("/job/create", {
        title: imported.title,
        company: imported.company || undefined,
        description: imported.description,
      });
      invalidateJobsCache();
      setJobs(prev => [created, ...prev]);
      setSelectedJob(created.id);
      setJobUrl("");

      if (selectedResume) {
        setToast({ msg: `Imported "${created.title}"! Running ATS match…`, type: "success" });
        await runAnalysisForPair(selectedResume, created.id);
      } else {
        setToast({ msg: `Imported "${created.title}"!`, type: "success" });
      }
    } catch (err) {
      const detail = err instanceof ApiError ? err.detail : "Could not import from URL";
      setToast({ msg: detail, type: "error" });
      setShowAdd(true);
    } finally {
      setImportingUrl(false);
    }
  }

  async function saveJob() {
    if (!newJob.title.trim() || newJob.description.trim().length < 50) {
      setToast({ msg: "Title and description (min 50 chars) required", type: "error" }); return;
    }
    setSaving(true);
    try {
      const j = await api.post<Job>("/job/create", {
        title: newJob.title.trim(),
        company: newJob.company.trim() || undefined,
        description: newJob.description.trim(),
      });
      invalidateJobsCache();
      setJobs(prev => [j, ...prev]);
      setSelectedJob(j.id);
      setShowAdd(false);
      setNewJob({ title: "", company: "", description: "" });
      if (selectedResume) {
        setToast({ msg: "Job saved! Running ATS match now…", type: "success" });
        await runAnalysisForPair(selectedResume, j.id);
      } else {
        setToast({ msg: "Job saved!", type: "success" });
      }
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Failed to save job", type: "error" });
    } finally {
      setSaving(false);
    }
  }

  async function exportPDF() {
    if (!atsResult) return;
    try {
      const res = await api.get<{ download_url: string }>(`/ats/export/${atsResult.id}`);
      if (res.download_url.includes("/status/")) {
        setToast({ msg: "PDF export queued. Refresh in a moment.", type: "info" });
      } else {
        await api.download(res.download_url);
      }
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "PDF export failed", type: "error" });
    }
  }

  async function trackCurrentJob() {
    if (!selectedJob) return;
    const job = jobs.find(j => j.id === selectedJob);
    if (!job) return;
    try {
      await api.post("/tracker/create", {
        role_title: job.title,
        company: job.company || undefined,
        job_id: job.id,
        resume_id: selectedResume || undefined,
        ats_score: atsResult?.overall_score,
        stage: "saved",
      });
      setToast({ msg: `Pinned "${job.title}" to your Application Tracker!`, type: "success" });
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not track application", type: "error" });
    }
  }

  return (
    <AppShell>
      <div style={{ display: "flex", flexDirection: "column", gap: "1.5rem" }}>
        <div className="flex-between" style={{ gap: "1rem", flexWrap: "wrap" }}>
          <div>
            <h1>Job Match</h1>
            <p style={{ color: "var(--text-muted)", fontSize: "0.875rem", marginTop: "0.25rem" }}>
              AI reads your resume, suggests fitting roles, or lets you test any job posting
            </p>
          </div>
          <button className="btn btn-secondary btn-sm" onClick={() => setShowAdd(v => !v)}>
            {showAdd ? "✕ Close Custom JD" : "+ Paste Custom JD"}
          </button>
        </div>

        {/* No parsed resume yet */}
        {resumesLoaded && resumes.length === 0 && (
          <div className="card" style={{
            display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap",
            borderColor: "rgba(217,119,6,0.3)", background: "var(--accent-subtle)",
          }}>
            <div>
              <h3>Upload your resume first</h3>
              <p style={{ fontSize: "0.875rem", color: "var(--text-secondary)", marginTop: "0.25rem" }}>
                Once your PDF resume is parsed, SmartHire AI will detect your skills and suggest roles automatically.
              </p>
            </div>
            <Link href="/resume" className="btn btn-primary">
              Upload Resume →
            </Link>
          </div>
        )}

        {/* Resume Context + AI Suggested Roles */}
        {resumes.length > 0 && (
          <div className="card" style={{ display: "flex", flexDirection: "column", gap: "1.25rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
              <div>
                <h3 style={{ margin: 0 }}>Are you looking for roles like these?</h3>
                <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", marginTop: "0.25rem" }}>
                  {suggestionsData?.candidate_headline
                    ? `Detected profile: ${suggestionsData.candidate_headline} — click any role to score your resume immediately.`
                    : "SmartHire AI inspects your resume to suggest matching target roles."}
                </p>
              </div>
              {resumes.length > 1 && (
                <div style={{ minWidth: "220px" }}>
                  <select
                    className="form-input"
                    aria-label="Active Resume"
                    value={selectedResume}
                    onChange={e => setSelectedResume(e.target.value)}
                  >
                    {resumes.map(r => (
                      <option key={r.id} value={r.id}>{r.filename}</option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            {suggestionsData && suggestionsData.inferred_skills.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.375rem", alignItems: "center" }}>
                <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginRight: "0.25rem" }}>
                  Skills on resume:
                </span>
                {suggestionsData.inferred_skills.slice(0, 10).map(skill => (
                  <span key={skill} className="badge badge-muted">{skill}</span>
                ))}
              </div>
            )}

            {loadingSuggestions ? (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))", gap: "0.875rem" }}>
                {[...Array(3)].map((_, i) => (
                  <div key={i} className="skeleton" style={{ height: "160px", borderRadius: "var(--radius-md)" }} />
                ))}
              </div>
            ) : suggestionsData && suggestionsData.suggestions.length > 0 ? (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))", gap: "0.875rem" }}>
                {suggestionsData.suggestions.map(role => {
                  const isBusy = activeSuggestionTitle === role.title && loading;
                  return (
                    <div
                      key={role.title}
                      style={{
                        background: "var(--bg-secondary)",
                        border: "1px solid var(--border)",
                        borderRadius: "var(--radius-md)",
                        padding: "1rem",
                        display: "flex",
                        flexDirection: "column",
                        justifyContent: "space-between",
                        gap: "0.75rem",
                      }}
                    >
                      <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.5rem" }}>
                          <div style={{ fontWeight: 600, fontSize: "0.9375rem", color: "var(--text-primary)" }}>
                            {role.title}
                          </div>
                          <span className="badge badge-accent" style={{ flexShrink: 0 }}>
                            {role.seniority}
                          </span>
                        </div>
                        <p style={{ fontSize: "0.78rem", color: "var(--text-secondary)", lineHeight: 1.45 }}>
                          {role.match_reason}
                        </p>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.3rem" }}>
                          {role.required_skills.slice(0, 5).map(skill => (
                            <span key={skill} className="badge badge-muted">{skill}</span>
                          ))}
                        </div>
                      </div>
                      <button
                        className="btn btn-primary btn-sm"
                        style={{ width: "100%", justifyContent: "center" }}
                        disabled={loading || creatingQuickRole}
                        onClick={() => matchSuggestedRole(role)}
                      >
                        {isBusy ? "Scoring…" : "Check Match →"}
                      </button>
                    </div>
                  );
                })}
              </div>
            ) : null}

            {/* Quick single-field role lookup */}
            <form
              onSubmit={handleQuickRoleSubmit}
              style={{
                display: "flex",
                gap: "0.75rem",
                alignItems: "center",
                flexWrap: "wrap",
                paddingTop: "0.75rem",
                borderTop: "1px solid var(--border)",
              }}
            >
              <span style={{ fontSize: "0.8125rem", color: "var(--text-muted)" }}>
                Different role?
              </span>
              <input
                className="form-input"
                style={{ flex: 1, minWidth: "220px" }}
                placeholder="Type any target title (e.g. DevOps Engineer, Data Analyst) — no JD paste needed"
                value={quickRoleTitle}
                onChange={e => setQuickRoleTitle(e.target.value)}
              />
              <button
                type="submit"
                className="btn btn-primary btn-sm"
                disabled={creatingQuickRole || loading || importingUrl || !quickRoleTitle.trim()}
              >
                {creatingQuickRole ? "Generating…" : "Match Role →"}
              </button>
            </form>

            {/* Import directly from a public job URL */}
            <form
              onSubmit={handleImportUrl}
              style={{
                display: "flex",
                gap: "0.75rem",
                alignItems: "center",
                flexWrap: "wrap",
              }}
            >
              <span style={{ fontSize: "0.8125rem", color: "var(--text-muted)" }}>
                Have a link?
              </span>
              <input
                type="url"
                className="form-input"
                style={{ flex: 1, minWidth: "220px" }}
                placeholder="Paste job posting URL (Greenhouse, Lever, Ashby, company careers page...)"
                value={jobUrl}
                onChange={e => setJobUrl(e.target.value)}
              />
              <button
                type="submit"
                className="btn btn-secondary btn-sm"
                disabled={importingUrl || loading || !jobUrl.trim()}
              >
                {importingUrl ? "Importing…" : "Import URL & Match →"}
              </button>
            </form>
          </div>
        )}

        {/* Optional Paste Full JD Form (only shown when user asks for it) */}
        {showAdd && (
          <div className="card animate-fade-in">
            <h3 style={{ marginBottom: "0.25rem" }}>Paste a Specific Job Posting</h3>
            <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", marginBottom: "1rem" }}>
              Use this when you want to test your resume against an exact company job description.
            </p>
            <div style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.875rem" }}>
                <div className="form-group">
                  <label className="form-label">Job Title *</label>
                  <input className="form-input" placeholder="Senior Software Engineer"
                    value={newJob.title} onChange={e => setNewJob(p => ({ ...p, title: e.target.value }))} />
                </div>
                <div className="form-group">
                  <label className="form-label">Company</label>
                  <input className="form-input" placeholder="Acme Corp"
                    value={newJob.company} onChange={e => setNewJob(p => ({ ...p, company: e.target.value }))} />
                </div>
              </div>
              <div className="form-group">
                <label className="form-label">
                  Job Description * ({newJob.description.trim().length}/50 min chars)
                </label>
                <textarea className="form-input form-textarea" rows={6}
                  placeholder="Paste the full job description here..."
                  value={newJob.description} onChange={e => setNewJob(p => ({ ...p, description: e.target.value }))} />
              </div>
              <div style={{ display: "flex", gap: "0.75rem", justifyContent: "flex-end" }}>
                <button className="btn btn-secondary" onClick={() => setShowAdd(false)} disabled={saving}>Cancel</button>
                <button className="btn btn-primary" onClick={saveJob} disabled={saving || loading}>
                  {saving ? "Saving..." : selectedResume ? "Save & Analyze →" : "Save Job"}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Saved Jobs Bar (when user already has saved jobs) */}
        {jobs.length > 0 && resumes.length > 0 && (
          <div className="card">
            <div style={{ display: "grid", gridTemplateColumns: "1fr auto", gap: "1rem", alignItems: "flex-end" }}>
              <div className="form-group">
                <label className="form-label">Saved Target Roles ({jobs.length})</label>
                <select className="form-input" value={selectedJob} onChange={e => setSelectedJob(e.target.value)}>
                  <option value="">Select saved role...</option>
                  {jobs.map(j => <option key={j.id} value={j.id}>{j.title}{j.company ? ` — ${j.company}` : ""}</option>)}
                </select>
              </div>
              <button
                className="btn btn-secondary"
                onClick={runAnalysis}
                disabled={loading || !selectedResume || !selectedJob}
                style={{ whiteSpace: "nowrap" }}
              >
                {loading ? "Analyzing…" : "Re-Run ATS Match →"}
              </button>
            </div>
          </div>
        )}

        <div ref={resultSectionRef} style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          {loading && (
            <TaskProgressCard
              title="Running ATS Match"
              progress={taskState.progress}
              message={taskState.message}
              subtitle="Usually completes in 5–15 seconds"
            />
          )}

          {/* ATS Result */}
          {atsResult && (
            <div className="animate-fade-in" style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              {/* Overall */}
              <div className="card" style={{ display: "flex", alignItems: "center", gap: "2rem", flexWrap: "wrap" }}>
                <ScoreRing score={atsResult.overall_score} size={90} strokeWidth={7} />
                <div style={{ flex: 1, minWidth: "200px" }}>
                  <h2>ATS Score: {Math.round(atsResult.overall_score)} / 100</h2>
                  <p style={{ marginTop: "0.25rem", fontSize: "0.875rem" }}>
                    {atsResult.overall_score >= 75 ? "Strong match — good chance of passing ATS filters"
                      : atsResult.overall_score >= 50 ? "Moderate match — consider improvements below"
                      : "Low match — significant improvements recommended"}
                  </p>
                </div>
                <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                  <button className="btn btn-secondary btn-sm" onClick={trackCurrentJob}>📌 Track Application</button>
                  <button className="btn btn-secondary btn-sm" onClick={exportPDF}>↓ Export PDF</button>
                </div>
              </div>

              {/* Components + Keywords */}
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>
                <div className="card">
                  <h3 style={{ marginBottom: "1rem" }}>Score Breakdown</h3>
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
                    {COMPONENT_META.map(([key, label, weight]) => (
                      <ProgressBar key={key} label={label} weight={weight}
                        score={atsResult.components[key as keyof ATSResult["components"]]?.score ?? 0} />
                    ))}
                  </div>
                </div>
                <div className="card">
                  <h3 style={{ marginBottom: "1rem" }}>Keywords</h3>
                  <p style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginBottom: "0.75rem" }}>Matched</p>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.375rem", marginBottom: "1rem" }}>
                    {atsResult.detailed_report?.matched_keywords?.slice(0,12).map(kw => (
                      <span key={kw} className="badge badge-success">{kw}</span>
                    ))}
                  </div>
                  <p style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginBottom: "0.75rem" }}>Missing</p>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.375rem" }}>
                    {atsResult.detailed_report?.missing_keywords?.slice(0,12).map(kw => (
                      <span key={kw} className="badge badge-danger">{kw}</span>
                    ))}
                  </div>
                </div>
              </div>

              {/* Recommendations */}
              {atsResult.detailed_report?.recommendations?.length > 0 && (
                <div className="card">
                  <h3 style={{ marginBottom: "0.875rem" }}>💡 Recommendations</h3>
                  <ul style={{ paddingLeft: "1.25rem", display: "flex", flexDirection: "column", gap: "0.5rem" }}>
                    {atsResult.detailed_report.recommendations.map((r, i) => (
                      <li key={i} style={{ fontSize: "0.875rem", color: "var(--text-secondary)" }}>{r}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* AI Resume Tailor Copilot + Tailored PDF Export */}
              {selectedResume && selectedJob && (
                <ResumeTailorPanel
                  resumeId={selectedResume}
                  jobId={selectedJob}
                  onNotify={(msg, type) => setToast({ msg, type })}
                />
              )}
            </div>
          )}
        </div>
      </div>
      {toast && <Toast message={toast.msg} type={toast.type} onClose={() => setToast(null)} />}
    </AppShell>
  );
}
