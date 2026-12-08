"use client";
/**
 * SmartHire AI — Cover Letter Generator Page
 * Select resume + job → choose tone + highlights → generate → edit → export PDF
 */
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import AppShell from "@/components/AppShell";
import TaskProgressCard from "@/components/TaskProgressCard";
import Toast from "@/components/Toast";
import { api, ApiError, getAccessToken } from "@/lib/api";
import { isAbortError, pollTaskStatus } from "@/lib/polling";
import { fetchJobs, fetchResumes } from "@/lib/workspace";

const TONES = ["professional", "confident", "enthusiastic", "formal"];

interface Resume { id: string; filename: string; status: string; }
interface Job { id: string; title: string; }
interface LetterSummary { id: string; tone: string; word_count: number; created_at: string; }

interface Letter {
  id: string; content: string; tone: string; word_count: number;
  job_id?: string; resume_id?: string; created_at: string;
}

export default function CoverLetterPage() {
  const [resumes, setResumes] = useState<Resume[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [letters, setLetters] = useState<LetterSummary[]>([]);
  const [activeLetter, setActiveLetter] = useState<Letter | null>(null);
  const [loading, setLoading] = useState(false);
  const [streamingText, setStreamingText] = useState("");
  const [dataReady, setDataReady] = useState(false);
  const [taskState, setTaskState] = useState<{ progress: number; message: string }>({
    progress: 10,
    message: "Preparing cover letter prompt…",
  });
  const [revealedCount, setRevealedCount] = useState<number | null>(null);
  const [editing, setEditing] = useState(false);
  const [editContent, setEditContent] = useState("");
  const [toast, setToast] = useState<{ msg: string; type: "success"|"error"|"info" } | null>(null);
  const pollAbortRef = useRef<AbortController | null>(null);

  const [form, setForm] = useState({
    resume_id: "", job_id: "", tone: "professional",
    word_limit: 400, highlights: ""
  });

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchResumes().then(items => {
        if (active) setResumes(items.filter(r => r.status === "completed"));
      }),
      fetchJobs().then(items => {
        if (active) setJobs(items);
      }),
      api.get<{ items: LetterSummary[] }>("/cover-letter/list").then(d => {
        if (active) setLetters(d.items ?? []);
      }),
    ])
      .catch(err => {
        if (active) setToast({ msg: err instanceof ApiError ? err.detail : "Could not load cover letter workspace", type: "error" });
      })
      .finally(() => {
        if (active) setDataReady(true);
      });

    return () => {
      active = false;
      pollAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!activeLetter || revealedCount === null) return;
    if (revealedCount >= activeLetter.content.length) {
      const doneTimer = setTimeout(() => setRevealedCount(null), 0);
      return () => clearTimeout(doneTimer);
    }

    const step = Math.max(8, Math.ceil(activeLetter.content.length / 45));
    const timer = setTimeout(() => {
      setRevealedCount((prev) =>
        prev === null ? null : Math.min(activeLetter.content.length, prev + step)
      );
    }, 24);

    return () => clearTimeout(timer);
  }, [activeLetter, revealedCount]);

  async function generate() {
    if (!form.resume_id || !form.job_id) {
      setToast({ msg: "Select a resume and job", type: "error" }); return;
    }
    pollAbortRef.current?.abort();
    const controller = new AbortController();
    pollAbortRef.current = controller;

    setLoading(true);
    setActiveLetter(null);
    setStreamingText("");
    setRevealedCount(null);
    setEditing(false);
    setTaskState({ progress: 10, message: "Connecting to live AI stream…" });
    try {
      const highlights = form.highlights.split("\n").map(s=>s.trim()).filter(Boolean);
      const baseUrl = process.env.NEXT_PUBLIC_API_URL ?? "/api/v1";
      const token = getAccessToken();

      const streamResp = await fetch(`${baseUrl}/cover-letter/stream`, {
        method: "POST",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          resume_id: form.resume_id,
          job_id: form.job_id,
          tone: form.tone,
          word_limit: form.word_limit,
          highlights,
        }),
      });

      if (streamResp.ok && streamResp.body) {
        const reader = streamResp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let finishedLetter: Letter | null = null;

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const events = buffer.split("\n\n");
          buffer = events.pop() ?? "";

          for (const evt of events) {
            const dataLine = evt.split("\n").find((l) => l.startsWith("data:"));
            if (!dataLine) continue;
            const parsed = JSON.parse(dataLine.slice(5).trim()) as {
              type: "chunk" | "done" | "error";
              text?: string;
              message?: string;
              letter?: Letter;
            };
            if (parsed.type === "chunk" && parsed.text) {
              setStreamingText((prev) => prev + parsed.text);
            } else if (parsed.type === "done" && parsed.letter) {
              finishedLetter = parsed.letter;
            } else if (parsed.type === "error") {
              throw new Error(parsed.message || "Streaming error");
            }
          }
        }

        if (finishedLetter) {
          setStreamingText("");
          setActiveLetter(finishedLetter);
          setEditContent(finishedLetter.content);
          setLetters(prev => [{
            id: finishedLetter.id,
            tone: finishedLetter.tone,
            word_count: finishedLetter.word_count,
            created_at: finishedLetter.created_at,
          }, ...prev]);
          setToast({ msg: "Cover letter ready!", type: "success" });
          return;
        }
      }

      // Fallback to Celery polling if streaming endpoint returns non-OK or no body
      const res = await api.post<{ letter_id: string; task_id: string }>("/cover-letter/generate", {
        resume_id: form.resume_id, job_id: form.job_id,
        tone: form.tone, word_limit: form.word_limit, highlights,
      });
      await pollTaskStatus(`/cover-letter/status/${res.task_id}`, {
        signal: controller.signal,
        onProgress: (progress, message) => {
          setTaskState({
            progress: Math.max(12, progress),
            message: message || "Drafting tailored paragraphs…",
          });
        },
      });
      const letter = await api.get<Letter>(`/cover-letter/${res.letter_id}`);
      setActiveLetter(letter);
      setEditContent(letter.content);
      setRevealedCount(0);
      setLetters(prev => [{ id: letter.id, tone: letter.tone, word_count: letter.word_count, created_at: letter.created_at }, ...prev]);
      setToast({ msg: "Cover letter ready!", type: "success" });
    } catch (err) {
      if (isAbortError(err)) return;
      setStreamingText("");
      setToast({ msg: err instanceof Error ? err.message : "Could not generate cover letter", type: "error" });
    } finally { setLoading(false); }
  }

  async function saveEdits() {
    if (!activeLetter) return;
    try {
      const updated = await api.put<Letter>(`/cover-letter/${activeLetter.id}`, { content: editContent });
      setActiveLetter(updated);
      setRevealedCount(null);
      setEditing(false);
      setToast({ msg: "Changes saved", type: "success" });
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Failed to save edits", type: "error" });
    }
  }

  async function exportPDF() {
    if (!activeLetter) return;
    try {
      const res = await api.get<{ download_url: string }>(`/cover-letter/${activeLetter.id}/export`);
      await api.download(res.download_url);
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "PDF export failed", type: "error" });
    }
  }

  async function loadLetter(id: string) {
    try {
      const letter = await api.get<Letter>(`/cover-letter/${id}`);
      setRevealedCount(null);
      setActiveLetter(letter);
      setEditContent(letter.content);
      setEditing(false);
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not open letter", type: "error" });
    }
  }

  return (
    <AppShell>
      <div style={{ display: "flex", gap: "1.5rem", height: "calc(100vh - 4rem)" }}>

        {/* Left Panel */}
        <div style={{ width: "280px", display: "flex", flexDirection: "column", gap: "1rem", flexShrink: 0 }}>
          <h1 style={{ fontSize: "1.25rem" }}>Cover Letters</h1>

          {/* Generator Form */}
          <div className="card" style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
            <h4>Generate</h4>
            <div className="form-group">
              <label className="form-label">Resume</label>
              <select className="form-input" value={form.resume_id} onChange={e=>setForm(p=>({...p,resume_id:e.target.value}))}>
                <option value="">{dataReady && resumes.length === 0 ? "No resumes yet..." : "Select..."}</option>
                {resumes.map(r => <option key={r.id} value={r.id}>{r.filename.slice(0,28)}</option>)}
              </select>
              {dataReady && resumes.length === 0 && (
                <Link href="/resume" style={{ fontSize: "0.75rem", marginTop: "0.25rem" }}>Upload a resume →</Link>
              )}
            </div>
            <div className="form-group">
              <label className="form-label">Job</label>
              <select className="form-input" value={form.job_id} onChange={e=>setForm(p=>({...p,job_id:e.target.value}))}>
                <option value="">{dataReady && jobs.length === 0 ? "No saved jobs yet..." : "Select..."}</option>
                {jobs.map(j => <option key={j.id} value={j.id}>{j.title}</option>)}
              </select>
              {dataReady && jobs.length === 0 && (
                <Link href="/jobs" style={{ fontSize: "0.75rem", marginTop: "0.25rem" }}>Save a job description →</Link>
              )}
            </div>
            <div className="form-group">
              <label className="form-label">Tone</label>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.375rem" }}>
                {TONES.map(t => (
                  <button key={t} onClick={() => setForm(p=>({...p,tone:t}))}
                    className={`btn btn-sm ${form.tone === t ? "btn-primary" : "btn-secondary"}`}
                    style={{ textTransform: "capitalize" }}>{t}</button>
                ))}
              </div>
            </div>
            <div className="form-group">
              <label className="form-label">Word Limit: {form.word_limit}</label>
              <input type="range" min={100} max={800} step={50} value={form.word_limit}
                onChange={e=>setForm(p=>({...p,word_limit:+e.target.value}))}
                style={{ width: "100%", accentColor: "var(--accent)" }} />
            </div>
            <div className="form-group">
              <label className="form-label">Highlights (one per line)</label>
              <textarea className="form-input form-textarea" rows={3}
                placeholder="5 years Python experience&#10;Led team of 8 engineers"
                value={form.highlights} onChange={e=>setForm(p=>({...p,highlights:e.target.value}))} />
            </div>
            <button className="btn btn-primary" onClick={generate} disabled={loading}
              style={{ width: "100%", justifyContent: "center" }}>
              {loading ? <span className="animate-spin" style={{display:"inline-block"}}>⟳</span> : "Generate Letter"}
            </button>
          </div>

          {/* History */}
          {letters.length > 0 && (
            <div>
              <p style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginBottom: "0.5rem" }}>PAST LETTERS</p>
              {letters.slice(0,6).map(l => (
                <button key={l.id} onClick={() => loadLetter(l.id)}
                  className="btn btn-ghost btn-sm"
                  style={{ width: "100%", justifyContent: "space-between", marginBottom: "2px" }}>
                  <span style={{ textTransform: "capitalize" }}>{l.tone} · {l.word_count}w</span>
                  <span style={{ fontSize: "0.6875rem" }}>{new Date(l.created_at).toLocaleDateString()}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Right: Letter Preview / Editor */}
        <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: "1rem", overflow: "hidden" }}>
          {!activeLetter && !loading && (
            <div className="card flex-center" style={{ flex: 1, flexDirection: "column", gap: "1rem" }}>
              <div style={{ fontSize: "3rem" }}>✉️</div>
              <h3>No letter yet</h3>
              <p style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>
                Choose a resume and job, then click Generate
              </p>
            </div>
          )}

          {loading && !streamingText && (
            <div style={{ flex: 1, display: "flex", flexDirection: "column", justifyContent: "center" }}>
              <TaskProgressCard
                title="Writing Your Cover Letter"
                progress={taskState.progress}
                message={taskState.message}
                subtitle={`Target length: ~${form.word_limit} words`}
              />
            </div>
          )}

          {loading && streamingText && (
            <div className="card animate-fade-in" style={{ flex: 1, overflow: "auto", display: "flex", flexDirection: "column", gap: "0.75rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="badge badge-accent">Streaming live…</span>
                <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                  {streamingText.split(/\s+/).filter(Boolean).length} words
                </span>
              </div>
              <div style={{ fontSize: "0.9375rem", lineHeight: 1.8, color: "var(--text-primary)", whiteSpace: "pre-wrap" }}>
                {streamingText}
              </div>
            </div>
          )}

          {activeLetter && (
            <>
              {/* Toolbar */}
              <div className="flex-between">
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <span className="badge badge-muted" style={{ textTransform: "capitalize" }}>{activeLetter.tone}</span>
                  <span style={{ fontSize: "0.8125rem", color: "var(--text-muted)" }}>
                    {activeLetter.word_count} words
                  </span>
                </div>
                <div style={{ display: "flex", gap: "0.5rem" }}>
                  {revealedCount !== null && !editing && (
                    <button className="btn btn-ghost btn-sm" onClick={() => setRevealedCount(null)}>
                      Show all
                    </button>
                  )}
                  {editing ? (
                    <>
                      <button className="btn btn-secondary btn-sm" onClick={() => { setEditing(false); setEditContent(activeLetter.content); }}>
                        Cancel
                      </button>
                      <button className="btn btn-primary btn-sm" onClick={saveEdits}>Save</button>
                    </>
                  ) : (
                    <>
                      <button className="btn btn-secondary btn-sm" onClick={() => { setRevealedCount(null); setEditing(true); }}>✏️ Edit</button>
                      <button className="btn btn-primary btn-sm" onClick={exportPDF}>↓ PDF</button>
                    </>
                  )}
                </div>
              </div>

              {/* Content */}
              <div className="card animate-fade-in" style={{ flex: 1, overflow: "auto" }}>
                {editing ? (
                  <textarea
                    value={editContent}
                    onChange={e => setEditContent(e.target.value)}
                    style={{
                      width: "100%", height: "100%", minHeight: "400px",
                      background: "transparent", border: "none", outline: "none",
                      color: "var(--text-primary)", fontSize: "0.9375rem",
                      lineHeight: 1.8, resize: "none", fontFamily: "var(--font-sans)",
                    }}
                  />
                ) : (
                  <div style={{ fontSize: "0.9375rem", lineHeight: 1.8, color: "var(--text-primary)", whiteSpace: "pre-wrap" }}>
                    {revealedCount !== null
                      ? activeLetter.content.slice(0, revealedCount)
                      : activeLetter.content}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
      {toast && <Toast message={toast.msg} type={toast.type} onClose={() => setToast(null)} />}
    </AppShell>
  );
}
