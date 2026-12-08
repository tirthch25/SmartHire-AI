"use client";
/**
 * SmartHire AI — AI Resume Tailor Panel
 * Side-by-side bullet rewrite copilot with live ATS score simulation and PDF export.
 */
import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";

interface BulletRewrite {
  id: string;
  role_title: string;
  company?: string | null;
  original_bullet: string;
  rewritten_bullet: string;
  added_keywords: string[];
  reason: string;
}

interface TailorData {
  resume_id: string;
  job_id: string;
  job_title: string;
  company?: string | null;
  baseline_score: number;
  projected_score: number;
  tailored_summary: string;
  bullet_rewrites: BulletRewrite[];
  skills_to_highlight: string[];
  matched_keywords: string[];
  missing_keywords: string[];
}

interface PreviewScoreData {
  baseline_score: number;
  projected_score: number;
  score_delta: number;
  matched_keywords: string[];
  missing_keywords: string[];
}

interface ResumeTailorPanelProps {
  resumeId: string;
  jobId: string;
  onNotify: (msg: string, type: "success" | "error" | "info") => void;
}

export default function ResumeTailorPanel({
  resumeId,
  jobId,
  onNotify,
}: ResumeTailorPanelProps) {
  const [generating, setGenerating] = useState(false);
  const [exportingFmt, setExportingFmt] = useState<"pdf" | "docx" | null>(null);
  const [simulating, setSimulating] = useState(false);
  const [tailorData, setTailorData] = useState<TailorData | null>(null);

  const [useSummary, setUseSummary] = useState(true);
  const [summaryText, setSummaryText] = useState("");
  const [rewrites, setRewrites] = useState<BulletRewrite[]>([]);
  const [acceptedIds, setAcceptedIds] = useState<Set<string>>(new Set());
  const [selectedSkills, setSelectedSkills] = useState<Set<string>>(new Set());

  const [liveScore, setLiveScore] = useState<PreviewScoreData | null>(null);

  // Reset editor state cleanly when user switches resume or job
  useEffect(() => {
    const timer = setTimeout(() => {
      setTailorData(null);
      setLiveScore(null);
      setRewrites([]);
      setAcceptedIds(new Set());
      setSelectedSkills(new Set());
    }, 0);
    return () => clearTimeout(timer);
  }, [resumeId, jobId]);

  // Debounced live ATS score preview whenever edits or toggles change
  useEffect(() => {
    if (!tailorData) return;
    let active = true;
    const timer = setTimeout(async () => {
      setSimulating(true);
      try {
        const preview = await api.post<PreviewScoreData>(
          `/resume/${resumeId}/tailor/preview-score`,
          {
            job_id: jobId,
            tailored_summary: useSummary ? summaryText : undefined,
            accepted_bullets: rewrites
              .filter((b) => acceptedIds.has(b.id))
              .map((b) => ({
                role_title: b.role_title,
                original_bullet: b.original_bullet,
                rewritten_bullet: b.rewritten_bullet,
              })),
            added_skills: Array.from(selectedSkills),
          }
        );
        if (active) setLiveScore(preview);
      } catch {
        // Keep previous displayed score if preview fails temporarily
      } finally {
        if (active) setSimulating(false);
      }
    }, 320);

    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [tailorData, resumeId, jobId, useSummary, summaryText, rewrites, acceptedIds, selectedSkills]);

  async function generateTailorPlan() {
    setGenerating(true);
    try {
      const data = await api.post<TailorData>(`/resume/${resumeId}/tailor`, {
        job_id: jobId,
      });
      setTailorData(data);
      setSummaryText(data.tailored_summary);
      setUseSummary(Boolean(data.tailored_summary));
      setRewrites(data.bullet_rewrites);
      setAcceptedIds(new Set(data.bullet_rewrites.map((b) => b.id)));
      setSelectedSkills(new Set(data.skills_to_highlight));
      setLiveScore({
        baseline_score: data.baseline_score,
        projected_score: data.projected_score,
        score_delta: Math.round((data.projected_score - data.baseline_score) * 100) / 100,
        matched_keywords: data.matched_keywords,
        missing_keywords: data.missing_keywords,
      });
    } catch (err) {
      onNotify(err instanceof ApiError ? err.detail : "Could not generate resume rewrites", "error");
    } finally {
      setGenerating(false);
    }
  }

  async function handleExportTailored(format: "pdf" | "docx") {
    setExportingFmt(format);
    try {
      const endpoint =
        format === "docx"
          ? `/resume/${resumeId}/tailor/export-docx`
          : `/resume/${resumeId}/tailor/export`;
      await api.downloadPost(endpoint, {
        tailored_summary: useSummary ? summaryText : undefined,
        accepted_bullets: rewrites
          .filter((b) => acceptedIds.has(b.id))
          .map((b) => ({
            role_title: b.role_title,
            original_bullet: b.original_bullet,
            rewritten_bullet: b.rewritten_bullet,
          })),
        added_skills: Array.from(selectedSkills),
      });
      onNotify(`Tailored ${format.toUpperCase()} resume downloaded!`, "success");
    } catch (err) {
      onNotify(err instanceof ApiError ? err.detail : `Could not export tailored ${format.toUpperCase()}`, "error");
    } finally {
      setExportingFmt(null);
    }
  }

  function toggleBullet(id: string) {
    setAcceptedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleSkill(skill: string) {
    setSelectedSkills((prev) => {
      const next = new Set(prev);
      if (next.has(skill)) next.delete(skill);
      else next.add(skill);
      return next;
    });
  }

  if (!tailorData) {
    return (
      <div
        className="card"
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "1rem",
          flexWrap: "wrap",
          background: "linear-gradient(135deg, var(--bg-card) 0%, var(--accent-soft) 100%)",
          borderColor: "rgba(217,119,6,0.3)",
        }}
      >
        <div>
          <h3 style={{ margin: 0 }}>✨ AI Resume Tailor Copilot</h3>
          <p style={{ fontSize: "0.85rem", color: "var(--text-secondary)", marginTop: "0.25rem" }}>
            Get side-by-side bullet rewrites weaving in missing keywords, preview your boosted ATS score live, and export a tailored PDF.
          </p>
        </div>
        <button
          className="btn btn-primary"
          onClick={generateTailorPlan}
          disabled={generating}
          style={{ whiteSpace: "nowrap" }}
        >
          {generating ? "Generating Rewrites…" : "Optimize Resume for This Role →"}
        </button>
      </div>
    );
  }

  const baseScore = Math.round(liveScore?.baseline_score ?? tailorData.baseline_score);
  const projectedScore = Math.round(liveScore?.projected_score ?? tailorData.projected_score);
  const delta = Math.round(projectedScore - baseScore);

  return (
    <div className="card animate-fade-in" style={{ display: "flex", flexDirection: "column", gap: "1.25rem" }}>
      {/* Header + Live Score Delta */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
        <div>
          <h3 style={{ margin: 0 }}>✨ AI Resume Tailor — {tailorData.job_title}</h3>
          <p style={{ fontSize: "0.8125rem", color: "var(--text-muted)", marginTop: "0.2rem" }}>
            Toggle or edit suggestions below and watch your projected ATS score update in real time.
          </p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "0.5rem",
              padding: "0.375rem 0.75rem",
              borderRadius: "var(--radius-md)",
              background: "var(--bg-secondary)",
              border: "1px solid var(--border)",
              fontSize: "0.8125rem",
            }}
          >
            <span style={{ color: "var(--text-muted)" }}>Simulated Score:</span>
            <span style={{ fontWeight: 600 }}>{baseScore}</span>
            <span>→</span>
            <span style={{ fontWeight: 700, color: delta >= 0 ? "var(--success)" : "var(--warning)" }}>
              {projectedScore}
            </span>
            {delta !== 0 && (
              <span className={`badge ${delta > 0 ? "badge-success" : "badge-muted"}`}>
                {delta > 0 ? `+${delta}` : delta} pts
              </span>
            )}
            {simulating && <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>…</span>}
          </div>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <button
              className="btn btn-primary btn-sm"
              onClick={() => handleExportTailored("pdf")}
              disabled={exportingFmt !== null}
            >
              {exportingFmt === "pdf" ? "Building PDF…" : "↓ Tailored PDF"}
            </button>
            <button
              className="btn btn-secondary btn-sm"
              onClick={() => handleExportTailored("docx")}
              disabled={exportingFmt !== null}
            >
              {exportingFmt === "docx" ? "Building DOCX…" : "↓ Tailored DOCX"}
            </button>
          </div>
        </div>
      </div>

      {/* Tailored Summary */}
      <div
        style={{
          background: "var(--bg-secondary)",
          borderRadius: "var(--radius-md)",
          padding: "0.875rem 1rem",
          border: "1px solid var(--border)",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.5rem" }}>
          <span style={{ fontWeight: 600, fontSize: "0.85rem" }}>Tailored Professional Summary</span>
          <label style={{ display: "flex", alignItems: "center", gap: "0.375rem", fontSize: "0.8rem", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={useSummary}
              onChange={(e) => setUseSummary(e.target.checked)}
            />
            Include in tailored resume
          </label>
        </div>
        <textarea
          className="form-input form-textarea"
          rows={3}
          value={summaryText}
          disabled={!useSummary}
          onChange={(e) => setSummaryText(e.target.value)}
        />
      </div>

      {/* Skills to Highlight */}
      {tailorData.skills_to_highlight.length > 0 && (
        <div>
          <div style={{ fontWeight: 600, fontSize: "0.85rem", marginBottom: "0.5rem" }}>
            Keywords & Skills to Surface (click to include/exclude)
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.375rem" }}>
            {tailorData.skills_to_highlight.map((skill) => {
              const active = selectedSkills.has(skill);
              return (
                <button
                  key={skill}
                  type="button"
                  onClick={() => toggleSkill(skill)}
                  className={`badge ${active ? "badge-success" : "badge-muted"}`}
                  style={{ cursor: "pointer", border: "none" }}
                >
                  {active ? "✓ " : "+ "}
                  {skill}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Bullet Rewrites */}
      {rewrites.length > 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          <div style={{ fontWeight: 600, fontSize: "0.85rem" }}>
            Experience Bullet Upgrades ({acceptedIds.size}/{rewrites.length} applied)
          </div>
          {rewrites.map((item) => {
            const accepted = acceptedIds.has(item.id);
            return (
              <div
                key={item.id}
                style={{
                  border: `1px solid ${accepted ? "rgba(5,122,85,0.35)" : "var(--border)"}`,
                  borderRadius: "var(--radius-md)",
                  padding: "0.875rem 1rem",
                  background: accepted ? "rgba(5,122,85,0.03)" : "var(--bg-secondary)",
                  display: "flex",
                  flexDirection: "column",
                  gap: "0.5rem",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <div style={{ fontWeight: 600, fontSize: "0.8125rem" }}>
                    {item.role_title}
                    {item.company ? ` — ${item.company}` : ""}
                  </div>
                  <label style={{ display: "flex", alignItems: "center", gap: "0.375rem", fontSize: "0.8rem", cursor: "pointer" }}>
                    <input
                      type="checkbox"
                      checked={accepted}
                      onChange={() => toggleBullet(item.id)}
                    />
                    Apply rewrite
                  </label>
                </div>

                {item.original_bullet && (
                  <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    <strong>Original:</strong> {item.original_bullet}
                  </div>
                )}

                <textarea
                  className="form-input form-textarea"
                  rows={2}
                  value={item.rewritten_bullet}
                  disabled={!accepted}
                  onChange={(e) => {
                    const nextVal = e.target.value;
                    setRewrites((prev) =>
                      prev.map((row) =>
                        row.id === item.id ? { ...row, rewritten_bullet: nextVal } : row
                      )
                    );
                  }}
                />

                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <span style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                    {item.reason}
                  </span>
                  {item.added_keywords.length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "0.25rem" }}>
                      {item.added_keywords.map((kw) => (
                        <span key={kw} className="badge badge-accent">{kw}</span>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
