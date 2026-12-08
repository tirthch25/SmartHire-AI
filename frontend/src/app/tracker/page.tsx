"use client";
/**
 * SmartHire AI — Application Pipeline Tracker (Kanban)
 * Track jobs across Saved → Applied → Screening → Interview → Offer (+ Rejected).
 */
import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import AppShell from "@/components/AppShell";
import Toast from "@/components/Toast";
import { api, ApiError } from "@/lib/api";

type Stage = "saved" | "applied" | "screening" | "interview" | "offer" | "rejected";

interface TrackedApp {
  id: string;
  job_id?: string | null;
  resume_id?: string | null;
  role_title: string;
  company?: string | null;
  stage: Stage;
  ats_score?: number | null;
  job_url?: string | null;
  notes?: string | null;
  applied_at?: string | null;
  created_at: string;
  updated_at: string;
}

interface TrackerListResponse {
  items: TrackedApp[];
  total: number;
  stage_counts: Record<string, number>;
}

const ACTIVE_STAGES: { key: Stage; label: string; color: string }[] = [
  { key: "saved",     label: "Saved",     color: "var(--text-muted)" },
  { key: "applied",   label: "Applied",   color: "var(--info)" },
  { key: "screening", label: "Screening", color: "var(--accent)" },
  { key: "interview", label: "Interview", color: "var(--warning)" },
  { key: "offer",     label: "Offer",     color: "var(--success)" },
];

const ALL_STAGES: { key: Stage; label: string }[] = [
  ...ACTIVE_STAGES.map(({ key, label }) => ({ key, label })),
  { key: "rejected", label: "Rejected" },
];

export default function TrackerPage() {
  const [apps, setApps] = useState<TrackedApp[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [loading, setLoading] = useState(true);
  const [showAdd, setShowAdd] = useState(false);
  const [showRejected, setShowRejected] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editingNotesId, setEditingNotesId] = useState<string | null>(null);
  const [notesDraft, setNotesDraft] = useState("");
  const [toast, setToast] = useState<{ msg: string; type: "success" | "error" | "info" } | null>(null);

  const [form, setForm] = useState({
    role_title: "",
    company: "",
    stage: "saved" as Stage,
    job_url: "",
    notes: "",
  });

  async function loadTracker() {
    try {
      const data = await api.get<TrackerListResponse>("/tracker/list");
      setApps(data.items ?? []);
      setCounts(data.stage_counts ?? {});
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not load application tracker", type: "error" });
    }
  }

  useEffect(() => {
    let active = true;
    api.get<TrackerListResponse>("/tracker/list")
      .then((data) => {
        if (!active) return;
        setApps(data.items ?? []);
        setCounts(data.stage_counts ?? {});
      })
      .catch((err) => {
        if (active) {
          setToast({ msg: err instanceof ApiError ? err.detail : "Could not load application tracker", type: "error" });
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    if (!form.role_title.trim()) {
      setToast({ msg: "Role title is required", type: "error" });
      return;
    }
    setSaving(true);
    try {
      await api.post<TrackedApp>("/tracker/create", {
        role_title: form.role_title.trim(),
        company: form.company.trim() || undefined,
        stage: form.stage,
        job_url: form.job_url.trim() || undefined,
        notes: form.notes.trim() || undefined,
      });
      setForm({ role_title: "", company: "", stage: "saved", job_url: "", notes: "" });
      setShowAdd(false);
      await loadTracker();
      setToast({ msg: "Application added to tracker!", type: "success" });
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not add application", type: "error" });
    } finally {
      setSaving(false);
    }
  }

  async function moveStage(app: TrackedApp, nextStage: Stage) {
    if (app.stage === nextStage) return;
    try {
      const updated = await api.patch<TrackedApp>(`/tracker/${app.id}`, { stage: nextStage });
      setApps((prev) => prev.map((item) => (item.id === app.id ? updated : item)));
      setCounts((prev) => ({
        ...prev,
        [app.stage]: Math.max(0, (prev[app.stage] ?? 1) - 1),
        [nextStage]: (prev[nextStage] ?? 0) + 1,
      }));
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not update stage", type: "error" });
    }
  }

  async function saveNotes(appId: string) {
    try {
      const updated = await api.patch<TrackedApp>(`/tracker/${appId}`, { notes: notesDraft.trim() });
      setApps((prev) => prev.map((item) => (item.id === appId ? updated : item)));
      setEditingNotesId(null);
      setToast({ msg: "Notes saved", type: "success" });
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not save notes", type: "error" });
    }
  }

  async function deleteApp(app: TrackedApp) {
    try {
      await api.delete(`/tracker/${app.id}`);
      setApps((prev) => prev.filter((item) => item.id !== app.id));
      setCounts((prev) => ({
        ...prev,
        [app.stage]: Math.max(0, (prev[app.stage] ?? 1) - 1),
      }));
      setToast({ msg: "Removed from tracker", type: "info" });
    } catch (err) {
      setToast({ msg: err instanceof ApiError ? err.detail : "Could not delete entry", type: "error" });
    }
  }

  const columns = showRejected
    ? [...ACTIVE_STAGES, { key: "rejected" as Stage, label: "Rejected", color: "var(--danger)" }]
    : ACTIVE_STAGES;

  return (
    <AppShell>
      <div style={{ display: "flex", flexDirection: "column", gap: "1.5rem" }}>
        {/* Header */}
        <div className="flex-between" style={{ gap: "1rem", flexWrap: "wrap" }}>
          <div>
            <h1>Application Tracker</h1>
            <p style={{ color: "var(--text-muted)", fontSize: "0.875rem", marginTop: "0.25rem" }}>
              Move roles from saved benchmarks through interviews and offers
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.625rem", alignItems: "center", flexWrap: "wrap" }}>
            <button
              className={`btn btn-sm ${showRejected ? "btn-primary" : "btn-secondary"}`}
              onClick={() => setShowRejected((v) => !v)}
            >
              Archived / Rejected ({counts.rejected ?? 0})
            </button>
            <button className="btn btn-primary btn-sm" onClick={() => setShowAdd((v) => !v)}>
              {showAdd ? "✕ Cancel" : "+ Add Application"}
            </button>
          </div>
        </div>

        {/* Add Form */}
        {showAdd && (
          <form onSubmit={handleCreate} className="card animate-fade-in" style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
            <h3 style={{ margin: 0 }}>New Tracked Application</h3>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "0.875rem" }}>
              <div className="form-group">
                <label className="form-label">Role Title *</label>
                <input
                  className="form-input"
                  placeholder="Backend Engineer"
                  value={form.role_title}
                  onChange={(e) => setForm((p) => ({ ...p, role_title: e.target.value }))}
                />
              </div>
              <div className="form-group">
                <label className="form-label">Company</label>
                <input
                  className="form-input"
                  placeholder="Acme Corp"
                  value={form.company}
                  onChange={(e) => setForm((p) => ({ ...p, company: e.target.value }))}
                />
              </div>
              <div className="form-group">
                <label className="form-label">Stage</label>
                <select
                  className="form-input"
                  value={form.stage}
                  onChange={(e) => setForm((p) => ({ ...p, stage: e.target.value as Stage }))}
                >
                  {ALL_STAGES.map((s) => (
                    <option key={s.key} value={s.key}>{s.label}</option>
                  ))}
                </select>
              </div>
              <div className="form-group">
                <label className="form-label">Posting URL</label>
                <input
                  type="url"
                  className="form-input"
                  placeholder="https://..."
                  value={form.job_url}
                  onChange={(e) => setForm((p) => ({ ...p, job_url: e.target.value }))}
                />
              </div>
            </div>
            <div className="form-group">
              <label className="form-label">Notes</label>
              <input
                className="form-input"
                placeholder="Recruiter name, referral, interview notes..."
                value={form.notes}
                onChange={(e) => setForm((p) => ({ ...p, notes: e.target.value }))}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: "0.625rem" }}>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setShowAdd(false)}>
                Cancel
              </button>
              <button type="submit" className="btn btn-primary btn-sm" disabled={saving}>
                {saving ? "Saving…" : "Add Card →"}
              </button>
            </div>
          </form>
        )}

        {/* Board */}
        {loading ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "1rem" }}>
            {[...Array(4)].map((_, i) => (
              <div key={i} className="skeleton" style={{ height: "260px", borderRadius: "var(--radius-lg)" }} />
            ))}
          </div>
        ) : apps.length === 0 ? (
          <div className="card" style={{ textAlign: "center", padding: "3rem 1.5rem", display: "flex", flexDirection: "column", gap: "0.875rem", alignItems: "center" }}>
            <div style={{ fontSize: "2.5rem" }}>📌</div>
            <h3 style={{ margin: 0 }}>Your application pipeline is empty</h3>
            <p style={{ fontSize: "0.875rem", color: "var(--text-muted)", maxWidth: "460px" }}>
              Run a match on Job Match and click <strong>Track Application</strong>, or click <strong>+ Add Application</strong> above to track any opportunity.
            </p>
            <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap" }}>
              <Link href="/jobs" className="btn btn-primary btn-sm">Go to Job Match →</Link>
              <button className="btn btn-secondary btn-sm" onClick={() => setShowAdd(true)}>+ Add Manually</button>
            </div>
          </div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(225px, 1fr))", gap: "1rem", alignItems: "start" }}>
            {columns.map((col, colIdx) => {
              const colApps = apps.filter((a) => a.stage === col.key);
              const prevStage = colIdx > 0 ? columns[colIdx - 1].key : null;
              const nextStage = colIdx < ACTIVE_STAGES.length - 1 ? ACTIVE_STAGES[colIdx + 1].key : null;

              return (
                <div
                  key={col.key}
                  style={{
                    background: "var(--bg-secondary)",
                    border: "1px solid var(--border)",
                    borderRadius: "var(--radius-lg)",
                    padding: "0.875rem",
                    display: "flex",
                    flexDirection: "column",
                    gap: "0.75rem",
                    minHeight: "220px",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span style={{ fontWeight: 600, fontSize: "0.875rem", color: col.color }}>
                      {col.label}
                    </span>
                    <span className="badge badge-muted">{colApps.length}</span>
                  </div>

                  {colApps.length === 0 ? (
                    <p style={{ fontSize: "0.75rem", color: "var(--text-muted)", padding: "0.5rem 0" }}>
                      No roles in {col.label.toLowerCase()}.
                    </p>
                  ) : (
                    colApps.map((app) => (
                      <div
                        key={app.id}
                        className="card"
                        style={{ padding: "0.875rem", display: "flex", flexDirection: "column", gap: "0.5rem" }}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.5rem" }}>
                          <div style={{ minWidth: 0 }}>
                            <div style={{ fontWeight: 600, fontSize: "0.875rem", color: "var(--text-primary)" }}>
                              {app.role_title}
                            </div>
                            {app.company && (
                              <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                                {app.company}
                              </div>
                            )}
                          </div>
                          <button
                            className="btn btn-ghost btn-sm"
                            title="Delete"
                            style={{ padding: "2px 6px", fontSize: "0.75rem" }}
                            onClick={() => deleteApp(app)}
                          >
                            ✕
                          </button>
                        </div>

                        <div style={{ display: "flex", gap: "0.375rem", flexWrap: "wrap", alignItems: "center" }}>
                          {typeof app.ats_score === "number" && (
                            <span
                              className={`badge ${
                                app.ats_score >= 75 ? "badge-success" : app.ats_score >= 50 ? "badge-accent" : "badge-danger"
                              }`}
                            >
                              ATS {Math.round(app.ats_score)}%
                            </span>
                          )}
                          {app.job_url && (
                            <a
                              href={app.job_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              style={{ fontSize: "0.72rem" }}
                            >
                              Posting ↗
                            </a>
                          )}
                        </div>

                        {editingNotesId === app.id ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: "0.375rem" }}>
                            <textarea
                              className="form-input form-textarea"
                              rows={2}
                              value={notesDraft}
                              onChange={(e) => setNotesDraft(e.target.value)}
                              placeholder="Add interview dates or notes..."
                            />
                            <div style={{ display: "flex", gap: "0.375rem", justifyContent: "flex-end" }}>
                              <button className="btn btn-secondary btn-sm" onClick={() => setEditingNotesId(null)}>
                                Cancel
                              </button>
                              <button className="btn btn-primary btn-sm" onClick={() => saveNotes(app.id)}>
                                Save
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div
                            onClick={() => {
                              setEditingNotesId(app.id);
                              setNotesDraft(app.notes ?? "");
                            }}
                            style={{
                              fontSize: "0.75rem",
                              color: app.notes ? "var(--text-secondary)" : "var(--text-muted)",
                              cursor: "pointer",
                              padding: "0.3rem 0.45rem",
                              borderRadius: "var(--radius)",
                              background: "var(--bg-secondary)",
                            }}
                          >
                            {app.notes || "+ Add notes"}
                          </div>
                        )}

                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.375rem", paddingTop: "0.25rem", borderTop: "1px solid var(--border)" }}>
                          <div style={{ display: "flex", gap: "0.25rem" }}>
                            {prevStage && (
                              <button
                                className="btn btn-secondary btn-sm"
                                title={`Move to ${prevStage}`}
                                style={{ padding: "2px 8px" }}
                                onClick={() => moveStage(app, prevStage)}
                              >
                                ←
                              </button>
                            )}
                            {nextStage && (
                              <button
                                className="btn btn-primary btn-sm"
                                title={`Advance to ${nextStage}`}
                                style={{ padding: "2px 8px" }}
                                onClick={() => moveStage(app, nextStage)}
                              >
                                →
                              </button>
                            )}
                          </div>
                          <select
                            aria-label="Move stage"
                            className="form-input"
                            style={{ width: "auto", padding: "2px 6px", fontSize: "0.72rem" }}
                            value={app.stage}
                            onChange={(e) => moveStage(app, e.target.value as Stage)}
                          >
                            {ALL_STAGES.map((s) => (
                              <option key={s.key} value={s.key}>{s.label}</option>
                            ))}
                          </select>
                        </div>

                        <div style={{ display: "flex", gap: "0.625rem", fontSize: "0.72rem" }}>
                          <Link href="/interview">Prep Interview</Link>
                          <Link href="/cover-letter">Cover Letter</Link>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
      {toast && <Toast message={toast.msg} type={toast.type} onClose={() => setToast(null)} />}
    </AppShell>
  );
}
