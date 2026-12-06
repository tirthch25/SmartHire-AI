"use client";
/**
 * SmartHire AI — Dashboard Page
 * Shows summary stats, ATS score trend, component averages, top jobs, and activity feed.
 */
import { useEffect, useState } from "react";
import AppShell from "@/components/AppShell";
import ScoreRing from "@/components/ScoreRing";
import ProgressBar from "@/components/ProgressBar";
import { api } from "@/lib/api";
import { getMe } from "@/lib/auth";
import { readCache, writeCache } from "@/lib/polling";
import Link from "next/link";

interface Stats {
  total_resumes: number;
  total_analyses: number;
  total_jobs: number;
  total_cover_letters: number;
  average_ats_score: number;
  best_ats_score: number;
  last_upload: string | null;
}

interface ComponentAverages {
  keyword_match: number;
  formatting: number;
  section_completeness: number;
  skills_match: number;
  experience_relevance: number;
}

interface Analytics {
  component_averages: ComponentAverages;
  score_trend: { date: string; score: number; count: number }[];
  top_matched_jobs: { job_title: string; company: string; score: number; analysis_id: string }[];
}

interface Activity {
  activities: { type: string; description: string; timestamp: string }[];
}

const STAT_CARDS = [
  { key: "total_resumes",      label: "Resumes",         icon: "📄", href: "/resume" },
  { key: "total_analyses",     label: "ATS Analyses",    icon: "📊", href: "/resume" },
  { key: "total_jobs",         label: "Jobs Saved",      icon: "🎯", href: "/jobs" },
  { key: "total_cover_letters",label: "Cover Letters",   icon: "✉️",  href: "/cover-letter" },
] as const;

const COMPONENT_LABELS: Record<string, [string, string]> = {
  keyword_match:         ["Keyword Match",         "30%"],
  formatting:            ["Formatting",            "15%"],
  section_completeness:  ["Section Completeness",  "15%"],
  skills_match:          ["Skills Match",          "20%"],
  experience_relevance:  ["Experience Relevance",  "20%"],
};

interface DashboardBundle {
  stats: Stats;
  analytics: Analytics;
  activity: Activity;
}

const ONBOARDING_STEPS = [
  {
    step: "1",
    title: "Upload your resume",
    desc: "Drop a PDF or DOCX to extract your skills and structure automatically.",
    href: "/resume",
    cta: "Upload Resume",
  },
  {
    step: "2",
    title: "Add a target role",
    desc: "Paste any job description to see your semantic ATS match score and gaps.",
    href: "/jobs",
    cta: "Add Job",
  },
  {
    step: "3",
    title: "Prep & tailor",
    desc: "Generate role-specific interview questions and a tailored cover letter.",
    href: "/interview",
    cta: "Start Prep",
  },
];

export default function DashboardPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [activity, setActivity] = useState<Activity | null>(null);
  const [firstName, setFirstName] = useState<string>("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    const cached = readCache<DashboardBundle>("dashboard_bundle", 5 * 60_000);
    if (cached) {
      Promise.resolve().then(() => {
        if (!active) return;
        setStats(cached.stats);
        setAnalytics(cached.analytics);
        setActivity(cached.activity);
        setLoading(false);
      });
    }

    getMe()
      .then((u) => {
        if (active && u.full_name) {
          setFirstName(u.full_name.trim().split(/\s+/)[0]);
        }
      })
      .catch(() => {});

    Promise.all([
      api.get<Stats>("/dashboard/stats"),
      api.get<Analytics>("/dashboard/analytics?days=30"),
      api.get<Activity>("/dashboard/activity?limit=8"),
    ])
      .then(([s, a, act]) => {
        if (!active) return;
        setStats(s);
        setAnalytics(a);
        setActivity(act);
        setLoadError(null);
        writeCache<DashboardBundle>("dashboard_bundle", { stats: s, analytics: a, activity: act });
      })
      .catch((err) => {
        if (active && !cached) {
          setLoadError(err instanceof Error ? err.message : "Could not load dashboard metrics.");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, []);

  if (loading) return (
    <AppShell>
      <div style={{ display: "flex", flexDirection: "column", gap: "2rem" }}>
        <div>
          <div className="skeleton" style={{ height: "32px", width: "260px", marginBottom: "0.5rem" }} />
          <div className="skeleton" style={{ height: "18px", width: "220px" }} />
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "1rem" }}>
          {[...Array(4)].map((_, i) => (
            <div key={i} className="skeleton" style={{ height: "120px", borderRadius: "var(--radius-lg)" }} />
          ))}
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: "1rem" }}>
          <div className="skeleton" style={{ height: "260px", borderRadius: "var(--radius-lg)" }} />
          <div className="skeleton" style={{ height: "260px", borderRadius: "var(--radius-lg)" }} />
        </div>
      </div>
    </AppShell>
  );

  const isNewUser = stats?.total_resumes === 0;
  const greeting = firstName
    ? `${isNewUser ? "Welcome" : "Welcome back"}, ${firstName}`
    : "Dashboard";

  return (
    <AppShell>
      <div className="animate-fade-in" style={{ display: "flex", flexDirection: "column", gap: "2rem" }}>

        {/* Header */}
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-end", gap: "1rem", flexWrap: "wrap" }}>
          <div>
            <h1>{greeting}</h1>
            <p style={{ color: "var(--text-muted)", marginTop: "0.25rem", fontSize: "0.875rem" }}>
              {isNewUser
                ? "Let's get your first resume analyzed and matched to your target roles."
                : "Your resume performance and application momentum at a glance"}
            </p>
          </div>
          {!isNewUser && (
            <Link href="/resume" className="btn btn-primary btn-sm">
              + Upload Resume
            </Link>
          )}
        </div>

        {loadError && (
          <div className="card" style={{ borderColor: "rgba(220,38,38,0.35)", background: "rgba(220,38,38,0.05)" }}>
            <p style={{ color: "var(--error)", fontSize: "0.875rem" }}>{loadError}</p>
          </div>
        )}

        {isNewUser && (
          <div className="card" style={{
            background: "linear-gradient(135deg, var(--bg-card) 0%, var(--accent-soft) 100%)",
            borderColor: "rgba(217,119,6,0.3)",
          }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1rem", gap: "1rem", flexWrap: "wrap" }}>
              <div>
                <h3 style={{ color: "var(--text-primary)" }}>Start your SmartHire workflow</h3>
                <p style={{ fontSize: "0.8125rem", color: "var(--text-secondary)", marginTop: "0.2rem" }}>
                  Three quick steps from raw resume to interview-ready application.
                </p>
              </div>
              <Link href="/resume" className="btn btn-primary btn-sm">
                Upload First Resume →
              </Link>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: "0.875rem" }}>
              {ONBOARDING_STEPS.map((item) => (
                <Link key={item.step} href={item.href} style={{ textDecoration: "none" }}>
                  <div style={{
                    background: "var(--bg-card)",
                    border: "1px solid var(--border)",
                    borderRadius: "var(--radius-md)",
                    padding: "0.875rem 1rem",
                    height: "100%",
                    display: "flex",
                    flexDirection: "column",
                    justifyContent: "space-between",
                    gap: "0.5rem",
                  }}>
                    <div>
                      <span className="badge badge-accent" style={{ marginBottom: "0.5rem" }}>
                        Step {item.step}
                      </span>
                      <div style={{ fontWeight: 600, fontSize: "0.875rem", color: "var(--text-primary)" }}>
                        {item.title}
                      </div>
                      <p style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: "0.25rem", lineHeight: 1.5 }}>
                        {item.desc}
                      </p>
                    </div>
                    <span style={{ fontSize: "0.75rem", fontWeight: 600, color: "var(--accent-hover)" }}>
                      {item.cta} →
                    </span>
                  </div>
                </Link>
              ))}
            </div>
          </div>
        )}

        {/* Stat Cards */}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "1rem" }}>
          {STAT_CARDS.map(({ key, label, icon, href }) => (
            <Link key={key} href={href} style={{ textDecoration: "none" }}>
              <div className="card card-hover" style={{ cursor: "pointer" }}>
                <div style={{ fontSize: "1.5rem", marginBottom: "0.75rem" }}>{icon}</div>
                <div style={{ fontSize: "1.75rem", fontWeight: 700, color: "var(--text-primary)" }}>
                  {stats ? stats[key as keyof Stats] : "—"}
                </div>
                <div style={{ fontSize: "0.8125rem", color: "var(--text-muted)", marginTop: "0.25rem" }}>{label}</div>
              </div>
            </Link>
          ))}
        </div>

        {/* Score Overview + Component Averages */}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: "1rem" }}>

          {/* Overall Score Ring */}
          <div className="card" style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: "1rem" }}>
            <h3 style={{ alignSelf: "flex-start" }}>Average Score</h3>
            <ScoreRing score={stats?.average_ats_score ?? 0} size={100} strokeWidth={8} />
            <div style={{ textAlign: "center" }}>
              <div style={{ fontSize: "0.8125rem", color: "var(--text-muted)" }}>
                Best: <span style={{ color: "var(--success)", fontWeight: 600 }}>{Math.round(stats?.best_ats_score ?? 0)}</span>
              </div>
            </div>
            <Link href="/resume" className="btn btn-primary btn-sm" style={{ width: "100%", justifyContent: "center" }}>
              + Upload Resume
            </Link>
          </div>

          {/* Component Averages */}
          <div className="card">
            <h3 style={{ marginBottom: "1.25rem" }}>Component Averages</h3>
            {analytics?.component_averages ? (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
                {Object.entries(COMPONENT_LABELS).map(([key, [label, weight]]) => (
                  <ProgressBar
                    key={key}
                    label={label}
                    weight={weight}
                    score={analytics.component_averages[key as keyof ComponentAverages] ?? 0}
                  />
                ))}
              </div>
            ) : (
              <p style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>
                No analyses yet. <Link href="/resume">Upload a resume</Link> to get started.
              </p>
            )}
          </div>
        </div>

        {/* Top Jobs + Activity */}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>

          {/* Top Matched Jobs */}
          <div className="card">
            <h3 style={{ marginBottom: "1rem" }}>Top Matched Jobs</h3>
            {analytics?.top_matched_jobs?.length ? (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                {analytics.top_matched_jobs.map((job, i) => (
                  <div key={i} style={{
                    display: "flex", alignItems: "center", justifyContent: "space-between",
                    padding: "0.625rem 0.875rem",
                    background: "var(--bg-secondary)",
                    borderRadius: "var(--radius)",
                    border: "1px solid var(--border)",
                  }}>
                    <div>
                      <div style={{ fontSize: "0.875rem", fontWeight: 500, color: "var(--text-primary)" }}>
                        {job.job_title}
                      </div>
                      {job.company && (
                        <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>{job.company}</div>
                      )}
                    </div>
                    <ScoreRing score={job.score} size={44} strokeWidth={4} />
                  </div>
                ))}
              </div>
            ) : (
              <p style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>
                <Link href="/jobs">Add a job description</Link> to see match scores here.
              </p>
            )}
          </div>

          {/* Recent Activity */}
          <div className="card">
            <h3 style={{ marginBottom: "1rem" }}>Recent Activity</h3>
            {activity?.activities?.length ? (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                {activity.activities.map((a, i) => (
                  <div key={i} style={{ display: "flex", alignItems: "flex-start", gap: "0.75rem" }}>
                    <div style={{
                      width: "8px", height: "8px", borderRadius: "50%",
                      background: a.type.includes("ats") ? "var(--accent)"
                        : a.type.includes("cover") ? "var(--success)"
                        : "var(--text-muted)",
                      marginTop: "0.375rem", flexShrink: 0,
                    }} />
                    <div>
                      <div style={{ fontSize: "0.8125rem", color: "var(--text-secondary)" }}>{a.description}</div>
                      <div style={{ fontSize: "0.6875rem", color: "var(--text-muted)" }}>
                        {new Date(a.timestamp).toLocaleString()}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <p style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>No recent activity.</p>
            )}
          </div>
        </div>
      </div>
    </AppShell>
  );
}
