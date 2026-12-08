"use client";
/**
 * SmartHire AI — Resume Upload & Management Page
 * Upload PDF → poll Celery task → view parsed data + ATS trigger
 */
import { useEffect, useRef, useState } from "react";
import AppShell from "@/components/AppShell";
import Toast from "@/components/Toast";
import { api, ApiError } from "@/lib/api";
import { isAbortError, pollTaskStatus } from "@/lib/polling";
import {
  fetchResumes,
  getCachedResumes,
  invalidateResumesCache,
} from "@/lib/workspace";
import Link from "next/link";

interface ResumeSummary {
  id: string; filename: string; file_size: number; status: string; created_at: string;
}
interface UploadResponse { resume_id: string; task_id: string; status: string; }
interface TaskStatus { task_id: string; state: string; progress: number; message: string; result?: unknown; }

function StatusBadge({ status }: { status: string }) {
  const cls = status === "completed" ? "badge-success"
    : status === "processing" ? "badge-info"
    : status === "failed" ? "badge-danger"
    : "badge-muted";
  return <span className={`badge ${cls}`}>{status}</span>;
}

export default function ResumePage() {
  const [resumes, setResumes] = useState<ResumeSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [taskProgress, setTaskProgress] = useState<{ [key: string]: TaskStatus }>({});
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [toast, setToast] = useState<{ msg: string; type: "success"|"error"|"info" } | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const abortRefs = useRef<{ [taskId: string]: AbortController }>({});

  async function loadResumes() {
    try {
      const items = await fetchResumes(true);
      setResumes(items);
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not load resumes", type: "error" });
    }
  }

  useEffect(() => {
    let active = true;
    const cached = getCachedResumes();
    if (cached) {
      Promise.resolve().then(() => {
        if (!active) return;
        setResumes(cached);
        setLoading(false);
      });
    }

    fetchResumes(true)
      .then((items) => {
        if (active) setResumes(items);
      })
      .catch((err) => {
        if (active && !cached) {
          setToast({ msg: err instanceof ApiError ? err.detail : "Could not load resumes", type: "error" });
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    const controllers = abortRefs.current;
    return () => {
      active = false;
      Object.values(controllers).forEach((c) => c.abort());
    };
  }, []);

  async function uploadFile(file: File) {
    const DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
    const lowerName = file.name.toLowerCase();
    const validType =
      file.type === "application/pdf" ||
      file.type === DOCX_MIME ||
      lowerName.endsWith(".pdf") ||
      lowerName.endsWith(".docx");
    if (!validType) {
      setToast({ msg: "Only PDF and DOCX files are accepted", type: "error" }); return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setToast({ msg: "File must be under 10 MB", type: "error" }); return;
    }
    setUploading(true);
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await api.upload<UploadResponse>("/resume/upload", fd);
      invalidateResumesCache();
      setToast({ msg: "Resume uploaded! Extracting your experience and skills…", type: "success" });
      await loadResumes();
      void startPolling(res.task_id, res.resume_id);
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : "Upload failed";
      setToast({ msg, type: "error" });
    } finally {
      setUploading(false);
    }
  }

  async function startPolling(taskId: string, resumeId: string) {
    const controller = new AbortController();
    abortRefs.current[taskId] = controller;
    setTaskProgress((prev) => ({
      ...prev,
      [resumeId]: { task_id: taskId, state: "PENDING", progress: 10, message: "Queued for parsing…" },
    }));

    try {
      await pollTaskStatus(`/resume/task/${taskId}/status`, {
        signal: controller.signal,
        onProgress: (progress, message, state) => {
          setTaskProgress((prev) => ({
            ...prev,
            [resumeId]: { task_id: taskId, state, progress, message: message || "Parsing resume…" },
          }));
        },
      });
      await loadResumes();
      setToast({ msg: "Resume ready for ATS matching!", type: "success" });
    } catch (err) {
      if (isAbortError(err)) return;
      await loadResumes();
      setToast({
        msg: err instanceof Error ? err.message : "Resume processing failed",
        type: "error",
      });
    } finally {
      delete abortRefs.current[taskId];
    }
  }

  async function deleteResume(id: string) {
    setDeletingId(id);
    try {
      await api.delete(`/resume/${id}`);
      invalidateResumesCache();
      setResumes(prev => prev.filter(r => r.id !== id));
      setConfirmDeleteId(null);
      setToast({ msg: "Resume deleted", type: "info" });
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not delete resume", type: "error" });
    } finally {
      setDeletingId(null);
    }
  }

  async function downloadResume(id: string) {
    try {
      const res = await api.get<{ download_url: string }>(`/resume/${id}/download`);
      await api.download(res.download_url);
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Download failed", type: "error" });
    }
  }

  return (
    <AppShell>
      <div style={{ display: "flex", flexDirection: "column", gap: "2rem" }}>
        <div>
          <h1>Resumes</h1>
          <p style={{ color: "var(--text-muted)", fontSize: "0.875rem", marginTop: "0.25rem" }}>
            Upload your PDF or DOCX resume to get ATS scores and AI-powered insights
          </p>
        </div>

        {/* Drop Zone */}
        <div
          onDragOver={e => { e.preventDefault(); setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={e => { e.preventDefault(); setDragOver(false); const f = e.dataTransfer.files[0]; if (f) uploadFile(f); }}
          onClick={() => fileRef.current?.click()}
          className="card"
          style={{
            border: `2px dashed ${dragOver ? "var(--accent)" : "var(--border)"}`,
            background: dragOver ? "var(--accent-subtle)" : "var(--bg-card)",
            cursor: "pointer",
            textAlign: "center",
            padding: "3rem",
            transition: "all var(--transition)",
          }}
        >
          <input ref={fileRef} type="file" accept=".pdf,.docx" style={{ display: "none" }}
            onChange={e => { const f = e.target.files?.[0]; if (f) uploadFile(f); e.target.value = ""; }} />
          <div style={{ fontSize: "2.5rem", marginBottom: "1rem" }}>
            {uploading ? <span className="animate-spin" style={{ display: "inline-block" }}>⟳</span> : "📂"}
          </div>
          <p style={{ color: "var(--text-primary)", fontWeight: 500 }}>
            {uploading ? "Uploading..." : "Drop your PDF or DOCX here or click to browse"}
          </p>
          <p style={{ color: "var(--text-muted)", fontSize: "0.8125rem", marginTop: "0.375rem" }}>
            PDF or DOCX · Max 10 MB
          </p>
        </div>

        {/* Resumes List */}
        {loading ? (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            {[...Array(2)].map((_, i) => (
              <div key={i} className="skeleton" style={{ height: "82px", borderRadius: "var(--radius-lg)" }} />
            ))}
          </div>
        ) : resumes.length > 0 && (
          <div>
            <h3 style={{ marginBottom: "0.875rem" }}>Your Resumes ({resumes.length})</h3>
            <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
              {resumes.map(r => {
                const task = taskProgress[r.id];
                const isProcessing = task && task.state !== "SUCCESS" && task.state !== "FAILURE";
                return (
                  <div key={r.id} className="card" style={{ display: "flex", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
                    <div style={{ fontSize: "1.75rem" }}>📄</div>
                    <div style={{ flex: 1, minWidth: "200px" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.25rem" }}>
                        <span className="truncate" style={{ fontWeight: 500, fontSize: "0.9375rem" }}>{r.filename}</span>
                        <StatusBadge status={isProcessing ? "processing" : r.status} />
                      </div>
                      <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                        {(r.file_size / 1024).toFixed(0)} KB · {new Date(r.created_at).toLocaleDateString()}
                      </div>
                      {isProcessing && (
                        <div style={{ marginTop: "0.5rem" }}>
                          <div className="progress-bar">
                            <div className="progress-fill"
                              style={{ width: `${Math.max(8, task.progress)}%`, background: "var(--accent)" }} />
                          </div>
                          <div style={{ fontSize: "0.6875rem", color: "var(--text-muted)", marginTop: "0.25rem" }}>
                            {task.message || "Analyzing resume structure…"} ({Math.round(task.progress)}%)
                          </div>
                        </div>
                      )}
                    </div>
                    <div style={{ display: "flex", gap: "0.5rem", flexShrink: 0, alignItems: "center" }}>
                      {r.status === "completed" && (
                        <Link href={`/jobs?resume=${r.id}`} className="btn btn-primary btn-sm">
                          Analyze →
                        </Link>
                      )}
                      <button
                        className="btn btn-secondary btn-sm"
                        title="Download PDF"
                        onClick={() => downloadResume(r.id)}
                      >
                        ↓
                      </button>
                      {confirmDeleteId === r.id ? (
                        <div style={{ display: "flex", gap: "0.375rem", alignItems: "center" }}>
                          <button
                            className="btn btn-danger btn-sm"
                            disabled={deletingId === r.id}
                            onClick={() => deleteResume(r.id)}
                          >
                            {deletingId === r.id ? "Deleting..." : "Confirm"}
                          </button>
                          <button
                            className="btn btn-secondary btn-sm"
                            disabled={deletingId === r.id}
                            onClick={() => setConfirmDeleteId(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      ) : (
                        <button
                          className="btn btn-danger btn-sm"
                          title="Delete resume"
                          onClick={() => setConfirmDeleteId(r.id)}
                        >
                          ✕
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {!loading && resumes.length === 0 && !uploading && (
          <p style={{ color: "var(--text-muted)", textAlign: "center", padding: "2rem" }}>
            No resumes uploaded yet. Drop a PDF above to get started.
          </p>
        )}
      </div>
      {toast && <Toast message={toast.msg} type={toast.type} onClose={() => setToast(null)} />}
    </AppShell>
  );
}
