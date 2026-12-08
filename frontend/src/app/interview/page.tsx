"use client";
/**
 * SmartHire AI — Interview Assistant Page
 * Select resume + job → generate questions → view by category
 */
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import AppShell from "@/components/AppShell";
import TaskProgressCard from "@/components/TaskProgressCard";
import Toast from "@/components/Toast";
import { api, ApiError } from "@/lib/api";
import { isAbortError, pollTaskStatus } from "@/lib/polling";
import { fetchJobs, fetchResumes } from "@/lib/workspace";

interface AnswerFeedback {
  score: number;
  star_score: number;
  clarity_score: number;
  technical_score: number;
  strengths: string[];
  improvements: string[];
  follow_up_questions: string[];
  evaluated_at: string;
}

interface Question {
  id: number; question: string; category: string;
  difficulty: "easy"|"medium"|"hard"; hints?: string[]; sample_answer?: string;
  user_answer?: string | null; feedback?: AnswerFeedback | null;
}
interface Session {
  id: string; questions: Question[]; question_count: number; created_at: string;
}

const CATEGORIES = ["All", "Technical", "Behavioral", "Situational", "Culture Fit"];
const DIFF_COLOR: Record<string, string> = {
  easy: "var(--success)", medium: "var(--warning)", hard: "var(--danger)"
};
const DIFF_BG: Record<string, string> = {
  easy: "rgba(16,185,129,0.1)", medium: "rgba(245,158,11,0.1)", hard: "rgba(239,68,68,0.1)"
};

interface Resume { id: string; filename: string; status: string; }
interface Job { id: string; title: string; }
interface SessionSummary { id: string; question_count: number; created_at: string; }

export default function InterviewPage() {
  const [resumes, setResumes] = useState<Resume[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSession, setActiveSession] = useState<Session | null>(null);
  const [filter, setFilter] = useState("All");
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [answerDrafts, setAnswerDrafts] = useState<Record<number, string>>({});
  const [evaluatingId, setEvaluatingId] = useState<number | null>(null);
  const [dictatingId, setDictatingId] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [dataReady, setDataReady] = useState(false);
  const [taskState, setTaskState] = useState<{ progress: number; message: string }>({
    progress: 10,
    message: "Reviewing resume & job skills…",
  });
  const [toast, setToast] = useState<{ msg: string; type: "success"|"error"|"info" } | null>(null);
  const pollAbortRef = useRef<AbortController | null>(null);

  const [form, setForm] = useState({
    resume_id: "", job_id: "", difficulty: "medium",
    question_count: 15, focus_areas: ""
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
      api.get<{ items: SessionSummary[] }>("/interview/list").then(d => {
        if (active) setSessions(d.items ?? []);
      }),
    ])
      .catch(err => {
        if (active) setToast({ msg: err instanceof ApiError ? err.detail : "Could not load interview prep workspace", type: "error" });
      })
      .finally(() => {
        if (active) setDataReady(true);
      });

    return () => {
      active = false;
      pollAbortRef.current?.abort();
    };
  }, []);

  async function generate() {
    if (!form.resume_id || !form.job_id) {
      setToast({ msg: "Select a resume and job", type: "error" }); return;
    }
    pollAbortRef.current?.abort();
    const controller = new AbortController();
    pollAbortRef.current = controller;

    setLoading(true);
    setActiveSession(null);
    setTaskState({ progress: 10, message: "Analyzing your resume against the target role…" });
    try {
      const focus = form.focus_areas.split(",").map(s => s.trim()).filter(Boolean);
      const res = await api.post<{ session_id: string; task_id: string }>("/interview/generate", {
        resume_id: form.resume_id, job_id: form.job_id,
        difficulty: form.difficulty, question_count: form.question_count,
        focus_areas: focus,
      });
      await pollTaskStatus(`/interview/status/${res.task_id}`, {
        signal: controller.signal,
        onProgress: (progress, message) => {
          setTaskState({
            progress: Math.max(12, progress),
            message: message || "Crafting tailored questions & hints…",
          });
        },
      });
      const session = await api.get<Session>(`/interview/${res.session_id}`);
      setActiveSession(session);
      setSessions(prev => [{ id: session.id, question_count: session.question_count, created_at: session.created_at }, ...prev]);
      setToast({ msg: `${session.question_count} questions ready!`, type: "success" });
    } catch (err) {
      if (isAbortError(err)) return;
      setToast({ msg: err instanceof Error ? err.message : "Could not generate questions", type: "error" });
    } finally { setLoading(false); }
  }

  async function loadSession(id: string) {
    try {
      const session = await api.get<Session>(`/interview/${id}`);
      setActiveSession(session);
      setFilter("All");
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not load session", type: "error" });
    }
  }

  const filteredQ = activeSession?.questions.filter(q =>
    filter === "All" || q.category === filter
  ) ?? [];

  const evaluatedQuestions = activeSession?.questions.filter(q => q.feedback) ?? [];
  const avgPracticeScore = evaluatedQuestions.length > 0
    ? (evaluatedQuestions.reduce((acc, q) => acc + (q.feedback?.score ?? 0), 0) / evaluatedQuestions.length).toFixed(1)
    : null;

  async function evaluateAnswer(questionId: number) {
    if (!activeSession) return;
    const answer = (answerDrafts[questionId] ?? "").trim();
    if (answer.length < 15) {
      setToast({ msg: "Write at least a few sentences (15+ chars) to get coaching feedback.", type: "error" });
      return;
    }
    setEvaluatingId(questionId);
    try {
      const res = await api.post<{
        session_id: string;
        question_id: number;
        user_answer: string;
        feedback: AnswerFeedback;
      }>(`/interview/${activeSession.id}/questions/${questionId}/evaluate`, { answer });

      setActiveSession(prev => prev ? {
        ...prev,
        questions: prev.questions.map(q =>
          q.id === questionId ? { ...q, user_answer: res.user_answer, feedback: res.feedback } : q
        ),
      } : null);
      setToast({ msg: `Scored ${res.feedback.score}/10 — review coaching feedback below!`, type: "success" });
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not evaluate answer", type: "error" });
    } finally {
      setEvaluatingId(null);
    }
  }

  function startDictation(questionId: number) {
    type SpeechRecognitionCtor = new () => {
      lang: string;
      interimResults: boolean;
      maxAlternatives: number;
      onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
      onerror: (() => void) | null;
      onend: (() => void) | null;
      start: () => void;
    };
    const win = window as unknown as {
      SpeechRecognition?: SpeechRecognitionCtor;
      webkitSpeechRecognition?: SpeechRecognitionCtor;
    };
    const SpeechRec = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!SpeechRec) {
      setToast({ msg: "Voice dictation is not supported in this browser — type your answer below.", type: "info" });
      return;
    }
    const recognition = new SpeechRec();
    recognition.lang = "en-US";
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    setDictatingId(questionId);
    recognition.onresult = (event) => {
      const transcript = event.results[0]?.[0]?.transcript ?? "";
      if (transcript) {
        setAnswerDrafts(prev => ({
          ...prev,
          [questionId]: `${prev[questionId] ?? ""} ${transcript}`.trim(),
        }));
      }
    };
    recognition.onerror = () => setDictatingId(null);
    recognition.onend = () => setDictatingId(null);
    recognition.start();
  }

  return (
    <AppShell>
      <div style={{ display: "flex", gap: "1.5rem", height: "calc(100vh - 4rem)" }}>

        {/* Left: Controls + History */}
        <div style={{ width: "280px", display: "flex", flexDirection: "column", gap: "1rem", flexShrink: 0 }}>
          <h1 style={{ fontSize: "1.25rem" }}>Interview Prep</h1>

          {/* Generator Form */}
          <div className="card" style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
            <h4>Generate Questions</h4>
            <div className="form-group">
              <label className="form-label">Resume</label>
              <select className="form-input" value={form.resume_id} onChange={e => setForm(p=>({...p,resume_id:e.target.value}))}>
                <option value="">{dataReady && resumes.length === 0 ? "No resumes yet..." : "Select..."}</option>
                {resumes.map(r => <option key={r.id} value={r.id}>{r.filename.slice(0,28)}</option>)}
              </select>
              {dataReady && resumes.length === 0 && (
                <Link href="/resume" style={{ fontSize: "0.75rem", marginTop: "0.25rem" }}>Upload a resume →</Link>
              )}
            </div>
            <div className="form-group">
              <label className="form-label">Job</label>
              <select className="form-input" value={form.job_id} onChange={e => setForm(p=>({...p,job_id:e.target.value}))}>
                <option value="">{dataReady && jobs.length === 0 ? "No saved jobs yet..." : "Select..."}</option>
                {jobs.map(j => <option key={j.id} value={j.id}>{j.title}</option>)}
              </select>
              {dataReady && jobs.length === 0 && (
                <Link href="/jobs" style={{ fontSize: "0.75rem", marginTop: "0.25rem" }}>Save a job description →</Link>
              )}
            </div>
            <div className="form-group">
              <label className="form-label">Difficulty</label>
              <select className="form-input" value={form.difficulty} onChange={e => setForm(p=>({...p,difficulty:e.target.value}))}>
                <option value="easy">Easy</option>
                <option value="medium">Medium</option>
                <option value="hard">Hard</option>
              </select>
            </div>
            <div className="form-group">
              <label className="form-label">Count ({form.question_count})</label>
              <input type="range" min={5} max={30} value={form.question_count}
                onChange={e => setForm(p=>({...p,question_count:+e.target.value}))}
                style={{ width: "100%", accentColor: "var(--accent)" }} />
            </div>
            <div className="form-group">
              <label className="form-label">Focus Areas (comma-separated)</label>
              <input className="form-input" placeholder="system design, algorithms"
                value={form.focus_areas} onChange={e => setForm(p=>({...p,focus_areas:e.target.value}))} />
            </div>
            <button className="btn btn-primary" onClick={generate} disabled={loading}
              style={{ width: "100%", justifyContent: "center" }}>
              {loading ? <span className="animate-spin" style={{display:"inline-block"}}>⟳</span> : "Generate"}
            </button>
          </div>

          {/* Session History */}
          {sessions.length > 0 && (
            <div>
              <p style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginBottom: "0.5rem" }}>PAST SESSIONS</p>
              {sessions.slice(0,8).map(s => (
                <button key={s.id} onClick={() => loadSession(s.id)}
                  className="btn btn-ghost btn-sm"
                  style={{ width: "100%", justifyContent: "space-between", marginBottom: "2px" }}>
                  <span>{s.question_count} questions</span>
                  <span style={{ fontSize: "0.6875rem" }}>{new Date(s.created_at).toLocaleDateString()}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Right: Questions */}
        <div style={{ flex: 1, overflow: "auto", display: "flex", flexDirection: "column", gap: "1rem" }}>
          {!activeSession && !loading && (
            <div className="card flex-center" style={{ flex: 1, flexDirection: "column", gap: "1rem" }}>
              <div style={{ fontSize: "3rem" }}>💬</div>
              <h3>No questions yet</h3>
              <p style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>
                Select a resume and job, then click Generate
              </p>
            </div>
          )}

          {loading && (
            <div style={{ flex: 1, display: "flex", flexDirection: "column", justifyContent: "center" }}>
              <TaskProgressCard
                title="Preparing Your Interview Session"
                progress={taskState.progress}
                message={taskState.message}
                subtitle={`Crafting ${form.question_count} ${form.difficulty} questions`}
              />
            </div>
          )}

          {activeSession && (
            <>
              {/* Readiness Summary + Category Filter */}
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
                <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                  {CATEGORIES.map(cat => (
                    <button key={cat} onClick={() => setFilter(cat)}
                      className={`btn btn-sm ${filter === cat ? "btn-primary" : "btn-secondary"}`}>
                      {cat}
                      {cat === "All"
                        ? ` (${activeSession.questions.length})`
                        : ` (${activeSession.questions.filter(q => q.category === cat).length})`}
                    </button>
                  ))}
                </div>
                {avgPracticeScore && (
                  <span className="badge badge-success">
                    Practiced {evaluatedQuestions.length}/{activeSession.questions.length} · Avg {avgPracticeScore}/10
                  </span>
                )}
              </div>

              {/* Question Cards */}
              {filteredQ.map(q => (
                <div key={q.id} className="card" style={{ cursor: "pointer" }}
                  onClick={() => setExpanded(prev => {
                    const next = new Set(prev);
                    if (next.has(q.id)) { next.delete(q.id); } else { next.add(q.id); }
                    return next;
                  })}>
                  <div className="flex-between">
                    <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flex: 1, minWidth: 0, flexWrap: "wrap" }}>
                      <span style={{ fontSize: "0.75rem", color: "var(--text-muted)", flexShrink: 0 }}>#{q.id}</span>
                      <span className="badge" style={{ background: DIFF_BG[q.difficulty], color: DIFF_COLOR[q.difficulty], flexShrink: 0 }}>
                        {q.difficulty}
                      </span>
                      <span className="badge badge-muted" style={{ flexShrink: 0 }}>{q.category}</span>
                      {q.feedback && (
                        <span className={`badge ${q.feedback.score >= 7.5 ? "badge-success" : "badge-accent"}`}>
                          ★ {q.feedback.score}/10
                        </span>
                      )}
                    </div>
                    <span style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>
                      {expanded.has(q.id) ? "▲" : "▼"}
                    </span>
                  </div>
                  <p style={{ marginTop: "0.625rem", fontSize: "0.9375rem", color: "var(--text-primary)", lineHeight: 1.5 }}>
                    {q.question}
                  </p>
                  {expanded.has(q.id) && (
                    <div
                      className="animate-fade-in"
                      style={{ marginTop: "1rem", display: "flex", flexDirection: "column", gap: "0.75rem", cursor: "default" }}
                      onClick={(e) => e.stopPropagation()}
                    >
                      {q.hints && q.hints.length > 0 && (
                        <div style={{ padding: "0.75rem", background: "var(--bg-secondary)", borderRadius: "var(--radius)", borderLeft: "3px solid var(--accent)" }}>
                          <p style={{ fontSize: "0.75rem", color: "var(--accent)", fontWeight: 600, marginBottom: "0.375rem" }}>HINTS</p>
                          {q.hints.map((h, i) => <p key={i} style={{ fontSize: "0.8125rem", color: "var(--text-secondary)" }}>• {h}</p>)}
                        </div>
                      )}
                      {q.sample_answer && (
                        <div style={{ padding: "0.75rem", background: "var(--bg-secondary)", borderRadius: "var(--radius)", borderLeft: "3px solid var(--success)" }}>
                          <p style={{ fontSize: "0.75rem", color: "var(--success)", fontWeight: 600, marginBottom: "0.375rem" }}>SAMPLE ANSWER OUTLINE</p>
                          <p style={{ fontSize: "0.8125rem", color: "var(--text-secondary)" }}>{q.sample_answer}</p>
                        </div>
                      )}

                      {/* Interactive Practice Answer Coach */}
                      <div style={{ padding: "0.875rem", background: "var(--bg-secondary)", borderRadius: "var(--radius-md)", border: "1px solid var(--border)", display: "flex", flexDirection: "column", gap: "0.625rem" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                          <span style={{ fontSize: "0.75rem", fontWeight: 600, color: "var(--text-primary)" }}>
                            PRACTICE YOUR ANSWER
                          </span>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={dictatingId === q.id}
                            onClick={() => startDictation(q.id)}
                          >
                            {dictatingId === q.id ? "🎙️ Listening…" : "🎙️ Dictate"}
                          </button>
                        </div>
                        <textarea
                          className="form-input form-textarea"
                          rows={3}
                          placeholder="Structure your answer (Situation → Task → Action → Result)..."
                          value={answerDrafts[q.id] ?? q.user_answer ?? ""}
                          onChange={(e) => setAnswerDrafts(prev => ({ ...prev, [q.id]: e.target.value }))}
                        />
                        <div style={{ display: "flex", justifyContent: "flex-end" }}>
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            disabled={evaluatingId === q.id}
                            onClick={() => evaluateAnswer(q.id)}
                          >
                            {evaluatingId === q.id ? "Evaluating…" : q.feedback ? "Re-Evaluate Answer →" : "Evaluate My Answer →"}
                          </button>
                        </div>

                        {q.feedback && (
                          <div style={{ marginTop: "0.375rem", paddingTop: "0.75rem", borderTop: "1px solid var(--border)", display: "flex", flexDirection: "column", gap: "0.625rem" }}>
                            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
                              <span className={`badge ${q.feedback.score >= 7.5 ? "badge-success" : "badge-accent"}`}>
                                Overall: {q.feedback.score}/10
                              </span>
                              <span className="badge badge-muted">STAR: {q.feedback.star_score}/10</span>
                              <span className="badge badge-muted">Clarity: {q.feedback.clarity_score}/10</span>
                              <span className="badge badge-muted">Depth: {q.feedback.technical_score}/10</span>
                            </div>

                            {q.feedback.strengths.length > 0 && (
                              <div>
                                <p style={{ fontSize: "0.72rem", fontWeight: 600, color: "var(--success)", marginBottom: "0.2rem" }}>STRENGTHS</p>
                                {q.feedback.strengths.map((s, idx) => (
                                  <p key={idx} style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>✓ {s}</p>
                                ))}
                              </div>
                            )}

                            {q.feedback.improvements.length > 0 && (
                              <div>
                                <p style={{ fontSize: "0.72rem", fontWeight: 600, color: "var(--warning)", marginBottom: "0.2rem" }}>HOW TO IMPROVE</p>
                                {q.feedback.improvements.map((imp, idx) => (
                                  <p key={idx} style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>• {imp}</p>
                                ))}
                              </div>
                            )}

                            {q.feedback.follow_up_questions.length > 0 && (
                              <div style={{ padding: "0.625rem", background: "var(--bg-card)", borderRadius: "var(--radius)", borderLeft: "3px solid var(--info)" }}>
                                <p style={{ fontSize: "0.72rem", fontWeight: 600, color: "var(--info)", marginBottom: "0.25rem" }}>LIKELY FOLLOW-UP QUESTIONS</p>
                                {q.feedback.follow_up_questions.map((fq, idx) => (
                                  <p key={idx} style={{ fontSize: "0.8rem", color: "var(--text-primary)" }}>? {fq}</p>
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </>
          )}
        </div>
      </div>
      {toast && <Toast message={toast.msg} type={toast.type} onClose={() => setToast(null)} />}
    </AppShell>
  );
}
