"use client";
/**
 * SmartHire AI — Admin Trends & User Management Page
 * Accessible only to users with role === "admin".
 */
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import AppShell from "@/components/AppShell";
import ScoreRing from "@/components/ScoreRing";
import ProgressBar from "@/components/ProgressBar";
import Toast from "@/components/Toast";
import { api, ApiError } from "@/lib/api";
import { getMe, isPrivilegedRole, UserRole } from "@/lib/auth";

interface AdminOverview {
  period_days: number;
  totals: {
    users: number;
    active_users: number;
    new_users_period: number;
    resumes: number;
    jobs: number;
    analyses: number;
    cover_letters: number;
    interview_sessions: number;
  };
  resume_statuses: Record<string, number>;
  scores: {
    average_ats_score: number;
    best_ats_score: number;
    component_averages: {
      keyword_match: number;
      formatting: number;
      section_completeness: number;
      skills_match: number;
      experience_relevance: number;
    };
  };
  daily_trends: {
    date: string;
    new_users: number;
    resumes_uploaded: number;
    ats_analyses: number;
    avg_ats_score: number;
  }[];
  recent_activity: {
    type: string;
    user_email: string;
    description: string;
    timestamp: string;
  }[];
}

interface AdminUserRow {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  resumes_count: number;
  analyses_count: number;
  jobs_count: number;
}

const COMPONENT_META: [string, string, string][] = [
  ["keyword_match", "Keyword Match", "30%"],
  ["formatting", "Formatting", "15%"],
  ["section_completeness", "Section Completeness", "15%"],
  ["skills_match", "Skills Match", "20%"],
  ["experience_relevance", "Experience Relevance", "20%"],
];

export default function AdminPage() {
  const [currentUserId, setCurrentUserId] = useState<string>("");
  const [viewerRole, setViewerRole] = useState<UserRole>("user");
  const [days, setDays] = useState(30);
  const [search, setSearch] = useState("");
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUserRow[]>([]);
  const [totalUsers, setTotalUsers] = useState(0);
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [toast, setToast] = useState<{ msg: string; type: "success" | "error" | "info" } | null>(null);

  const fetchAdminData = useCallback(async (lookbackDays: number, query: string) => {
    const me = await getMe();
    if (!isPrivilegedRole(me.role)) {
      return { me, forbidden: true as const, overview: null, users: [] as AdminUserRow[], totalUsers: 0 };
    }
    const [ov, usr] = await Promise.all([
      api.get<AdminOverview>(`/admin/overview?days=${lookbackDays}`),
      api.get<{ items: AdminUserRow[]; total: number }>(
        `/admin/users?page=1&page_size=25&search=${encodeURIComponent(query)}`
      ),
    ]);
    return {
      me,
      forbidden: false as const,
      overview: ov,
      users: usr.items ?? [],
      totalUsers: usr.total ?? 0,
    };
  }, []);

  const refreshAdmin = useCallback(
    async (lookbackDays: number, query: string) => {
      setLoading(true);
      try {
        const res = await fetchAdminData(lookbackDays, query);
        setCurrentUserId(res.me.id);
        setViewerRole(res.me.role ?? "user");
        setForbidden(res.forbidden);
        if (!res.forbidden) {
          setOverview(res.overview);
          setUsers(res.users);
          setTotalUsers(res.totalUsers);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 403) {
          setForbidden(true);
        } else {
          setToast({
            msg: err instanceof ApiError ? err.detail : "Failed to load admin analytics",
            type: "error",
          });
        }
      } finally {
        setLoading(false);
      }
    },
    [fetchAdminData]
  );

  useEffect(() => {
    let active = true;
    fetchAdminData(days, "")
      .then((res) => {
        if (!active) return;
        setCurrentUserId(res.me.id);
        setViewerRole(res.me.role ?? "user");
        setForbidden(res.forbidden);
        if (!res.forbidden) {
          setOverview(res.overview);
          setUsers(res.users);
          setTotalUsers(res.totalUsers);
        }
      })
      .catch((err) => {
        if (!active) return;
        if (err instanceof ApiError && err.status === 403) {
          setForbidden(true);
        } else {
          setToast({
            msg: err instanceof ApiError ? err.detail : "Failed to load admin analytics",
            type: "error",
          });
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [days, fetchAdminData]);

  async function toggleUserField(
    user: AdminUserRow,
    patch: { is_active?: boolean; role?: "user" | "admin" }
  ) {
    setUpdatingId(user.id);
    try {
      const updated = await api.patch<AdminUserRow>(`/admin/users/${user.id}`, patch);
      setUsers((prev) =>
        prev.map((u) => (u.id === user.id ? { ...u, role: updated.role, is_active: updated.is_active } : u))
      );
      setToast({ msg: `Updated ${user.email}`, type: "success" });
    } catch (err) {
      setToast({
        msg: err instanceof ApiError ? err.detail : "Failed to update user",
        type: "error",
      });
    } finally {
      setUpdatingId(null);
    }
  }

  if (loading) {
    return (
      <AppShell>
        <div style={{ display: "flex", flexDirection: "column", gap: "1.5rem" }}>
          {[...Array(4)].map((_, i) => (
            <div key={i} className="skeleton" style={{ height: "84px", borderRadius: "var(--radius-lg)" }} />
          ))}
        </div>
      </AppShell>
    );
  }

  if (forbidden) {
    return (
      <AppShell>
        <div className="card" style={{ maxWidth: "520px", margin: "3rem auto", textAlign: "center", padding: "2.5rem" }}>
          <div style={{ fontSize: "2rem", marginBottom: "0.75rem" }}>🔒</div>
          <h2>Admin Access Required</h2>
          <p style={{ color: "var(--text-muted)", fontSize: "0.875rem", margin: "0.75rem 0 1.5rem" }}>
            This page is restricted to platform administrators.
          </p>
          <Link href="/dashboard" className="btn btn-primary">
            Back to Dashboard
          </Link>
        </div>
      </AppShell>
    );
  }

  const maxTrendActivity = Math.max(
    1,
    ...(overview?.daily_trends.map((d) => d.resumes_uploaded + d.ats_analyses + d.new_users) ?? [1])
  );

  return (
    <AppShell>
      <div style={{ display: "flex", flexDirection: "column", gap: "2rem" }}>
        {/* Header */}
        <div className="flex-between" style={{ flexWrap: "wrap", gap: "1rem" }}>
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: "0.625rem", flexWrap: "wrap" }}>
              <h1>Admin Trends & Analytics</h1>
              {viewerRole === "developer" && (
                <span
                  className="badge"
                  style={{
                    background: "rgba(99, 102, 241, 0.16)",
                    color: "var(--accent)",
                    border: "1px solid rgba(99, 102, 241, 0.35)",
                  }}
                >
                  Developer Control
                </span>
              )}
            </div>
            <p style={{ color: "var(--text-muted)", fontSize: "0.875rem", marginTop: "0.25rem" }}>
              {viewerRole === "developer"
                ? "Full developer access: platform analytics, admin role management, and user controls"
                : "Platform-wide usage, ATS trends, and standard user controls (only the Developer can grant/remove admins)"}
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            {[7, 30, 90].map((d) => (
              <button
                key={d}
                className={`btn btn-sm ${days === d ? "btn-primary" : "btn-secondary"}`}
                onClick={() => {
                  setLoading(true);
                  setDays(d);
                }}
              >
                {d}d
              </button>
            ))}
          </div>
        </div>

        {/* Platform Totals */}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: "1rem" }}>
          {[
            { label: "Total Users", value: overview?.totals.users ?? 0, sub: `${overview?.totals.active_users ?? 0} active` },
            { label: `New (${days}d)`, value: overview?.totals.new_users_period ?? 0, sub: "Signups" },
            { label: "Resumes", value: overview?.totals.resumes ?? 0, sub: `${overview?.resume_statuses.completed ?? 0} parsed` },
            { label: "Jobs Saved", value: overview?.totals.jobs ?? 0, sub: "Target roles" },
            { label: "ATS Analyses", value: overview?.totals.analyses ?? 0, sub: "Completed" },
            { label: "Cover Letters", value: overview?.totals.cover_letters ?? 0, sub: "Generated" },
            { label: "Interviews", value: overview?.totals.interview_sessions ?? 0, sub: "Sessions" },
          ].map((card) => (
            <div key={card.label} className="card">
              <div style={{ fontSize: "1.65rem", fontWeight: 700, color: "var(--text-primary)" }}>{card.value}</div>
              <div style={{ fontSize: "0.8125rem", fontWeight: 500, marginTop: "0.25rem" }}>{card.label}</div>
              <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: "0.15rem" }}>{card.sub}</div>
            </div>
          ))}
        </div>

        {/* Score Overview + Component Averages */}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: "1rem" }}>
          <div className="card" style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: "0.875rem" }}>
            <h3 style={{ alignSelf: "flex-start" }}>Platform Avg ATS</h3>
            <ScoreRing score={overview?.scores.average_ats_score ?? 0} size={100} strokeWidth={8} />
            <div style={{ fontSize: "0.8125rem", color: "var(--text-muted)" }}>
              Best: <span style={{ color: "var(--success)", fontWeight: 600 }}>{Math.round(overview?.scores.best_ats_score ?? 0)}</span>
            </div>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", justifyContent: "center" }}>
              <span className="badge badge-success">Done: {overview?.resume_statuses.completed ?? 0}</span>
              <span className="badge badge-danger">Failed: {overview?.resume_statuses.failed ?? 0}</span>
            </div>
          </div>

          <div className="card">
            <h3 style={{ marginBottom: "1.25rem" }}>Platform Component Averages</h3>
            <div style={{ display: "flex", flexDirection: "column", gap: "0.875rem" }}>
              {COMPONENT_META.map(([key, label, weight]) => (
                <ProgressBar
                  key={key}
                  label={label}
                  weight={weight}
                  score={
                    overview?.scores.component_averages[
                      key as keyof AdminOverview["scores"]["component_averages"]
                    ] ?? 0
                  }
                />
              ))}
            </div>
          </div>
        </div>

        {/* Daily Trends + Recent Activity */}
        <div style={{ display: "grid", gridTemplateColumns: "1.4fr 1fr", gap: "1rem" }}>
          <div className="card">
            <h3 style={{ marginBottom: "1rem" }}>Daily Activity Trends ({days}d)</h3>
            {overview?.daily_trends.length ? (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.625rem" }}>
                {overview.daily_trends.slice(-14).map((d) => {
                  const totalEvents = d.new_users + d.resumes_uploaded + d.ats_analyses;
                  const pct = Math.max(6, Math.round((totalEvents / maxTrendActivity) * 100));
                  return (
                    <div key={d.date} style={{ display: "grid", gridTemplateColumns: "92px 1fr 140px", gap: "0.75rem", alignItems: "center", fontSize: "0.8125rem" }}>
                      <span style={{ color: "var(--text-muted)" }}>{d.date}</span>
                      <div style={{ height: "10px", background: "var(--bg-secondary)", borderRadius: "999px", overflow: "hidden" }}>
                        <div style={{ width: `${pct}%`, height: "100%", background: "var(--accent)", borderRadius: "999px" }} />
                      </div>
                      <span style={{ color: "var(--text-secondary)", textAlign: "right" }}>
                        {d.new_users}u · {d.resumes_uploaded}r · {d.ats_analyses}a
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>No platform activity in this window.</p>
            )}
          </div>

          <div className="card">
            <h3 style={{ marginBottom: "1rem" }}>Recent Platform Activity</h3>
            {overview?.recent_activity.length ? (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                {overview.recent_activity.map((ev, idx) => (
                  <div key={idx} style={{ paddingBottom: "0.625rem", borderBottom: "1px solid var(--border)" }}>
                    <div style={{ fontSize: "0.8125rem", fontWeight: 500 }}>{ev.description}</div>
                    <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: "0.15rem" }}>
                      {ev.user_email} · {new Date(ev.timestamp).toLocaleString()}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <p style={{ color: "var(--text-muted)", fontSize: "0.875rem" }}>No recent events yet.</p>
            )}
          </div>
        </div>

        {/* User Management */}
        <div className="card">
          <div className="flex-between" style={{ marginBottom: "1rem", flexWrap: "wrap", gap: "0.75rem" }}>
            <h3>Users ({totalUsers})</h3>
            <div style={{ display: "flex", gap: "0.5rem" }}>
              <input
                className="form-input"
                placeholder="Search email or name..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                style={{ width: "240px" }}
              />
              <button className="btn btn-secondary btn-sm" onClick={() => refreshAdmin(days, search)}>
                Search
              </button>
            </div>
          </div>

          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.8125rem" }}>
              <thead>
                <tr style={{ textAlign: "left", color: "var(--text-muted)", borderBottom: "1px solid var(--border)" }}>
                  <th style={{ padding: "0.625rem 0.5rem" }}>User</th>
                  <th style={{ padding: "0.625rem 0.5rem" }}>Role</th>
                  <th style={{ padding: "0.625rem 0.5rem" }}>Status</th>
                  <th style={{ padding: "0.625rem 0.5rem" }}>Usage</th>
                  <th style={{ padding: "0.625rem 0.5rem", textAlign: "right" }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => {
                  const isSelf = u.id === currentUserId;
                  const isDeveloperViewer = viewerRole === "developer";
                  const targetIsDeveloper = u.role === "developer";
                  const targetIsAdmin = u.role === "admin";
                  const canManageRole = isDeveloperViewer && !isSelf && !targetIsDeveloper;
                  const canToggleActive =
                    !isSelf && !targetIsDeveloper && (isDeveloperViewer || !targetIsAdmin);

                  return (
                    <tr key={u.id} style={{ borderBottom: "1px solid var(--border)" }}>
                      <td style={{ padding: "0.75rem 0.5rem" }}>
                        <div style={{ fontWeight: 500 }}>{u.full_name}</div>
                        <div style={{ color: "var(--text-muted)", fontSize: "0.75rem" }}>{u.email}</div>
                      </td>
                      <td style={{ padding: "0.75rem 0.5rem" }}>
                        <span
                          className={`badge ${targetIsAdmin ? "badge-success" : ""}`}
                          style={
                            targetIsDeveloper
                              ? {
                                  background: "rgba(99, 102, 241, 0.18)",
                                  color: "var(--accent)",
                                  border: "1px solid rgba(99, 102, 241, 0.4)",
                                }
                              : undefined
                          }
                        >
                          {u.role}
                        </span>
                      </td>
                      <td style={{ padding: "0.75rem 0.5rem" }}>
                        <span className={`badge ${u.is_active ? "badge-success" : "badge-danger"}`}>
                          {u.is_active ? "active" : "disabled"}
                        </span>
                      </td>
                      <td style={{ padding: "0.75rem 0.5rem", color: "var(--text-secondary)" }}>
                        {u.resumes_count}r · {u.jobs_count}j · {u.analyses_count}a
                      </td>
                      <td style={{ padding: "0.75rem 0.5rem", textAlign: "right" }}>
                        <div style={{ display: "inline-flex", gap: "0.5rem", justifyContent: "flex-end" }}>
                          {canManageRole && (
                            <button
                              className="btn btn-secondary btn-sm"
                              disabled={updatingId === u.id}
                              onClick={() =>
                                toggleUserField(u, { role: targetIsAdmin ? "user" : "admin" })
                              }
                            >
                              {targetIsAdmin ? "Remove Admin" : "Make Admin"}
                            </button>
                          )}
                          <button
                            className="btn btn-secondary btn-sm"
                            disabled={!canToggleActive || updatingId === u.id}
                            title={
                              targetIsDeveloper
                                ? "Developer account is protected"
                                : !canToggleActive && targetIsAdmin
                                  ? "Only the Developer can modify admin accounts"
                                  : undefined
                            }
                            onClick={() => toggleUserField(u, { is_active: !u.is_active })}
                          >
                            {u.is_active ? "Disable" : "Enable"}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      </div>
      {toast && <Toast message={toast.msg} type={toast.type} onClose={() => setToast(null)} />}
    </AppShell>
  );
}
