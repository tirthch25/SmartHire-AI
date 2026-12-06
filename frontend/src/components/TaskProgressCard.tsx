"use client";
/**
 * SmartHire AI — Task Progress Card Component
 * Displays live Celery task progress, step message, and smooth progress bar.
 */

interface TaskProgressCardProps {
  title: string;
  progress: number;
  message: string;
  subtitle?: string;
}

export default function TaskProgressCard({
  title,
  progress,
  message,
  subtitle,
}: TaskProgressCardProps) {
  const clamped = Math.max(8, Math.min(100, Math.round(progress)));

  return (
    <div
      className="card animate-fade-in"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "1rem",
        justifyContent: "center",
        padding: "1.75rem",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "1rem" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "0.625rem" }}>
          <span
            className="animate-spin"
            style={{
              display: "inline-block",
              fontSize: "1.125rem",
              color: "var(--accent)",
            }}
          >
            ⟳
          </span>
          <h3 style={{ margin: 0 }}>{title}</h3>
        </div>
        <span className="badge badge-accent">{clamped}%</span>
      </div>

      <div className="progress-bar" style={{ height: "8px" }}>
        <div
          className="progress-fill"
          style={{
            width: `${clamped}%`,
            background: "var(--accent)",
          }}
        />
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
        <span style={{ fontSize: "0.875rem", color: "var(--text-primary)", fontWeight: 500 }}>
          {message || "Working on it…"}
        </span>
        {subtitle && (
          <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
            {subtitle}
          </span>
        )}
      </div>
    </div>
  );
}
