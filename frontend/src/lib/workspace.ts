/**
 * SmartHire AI — Shared Workspace Data Loaders
 * Caches resume and job lists in sessionStorage with in-flight deduplication
 * so navigating across Dashboard, Resumes, Job Match, Interview Prep, and Cover Letters
 * populates lists immediately without waiting for duplicate API calls.
 */

import { api } from "./api";
import { readCache, removeCache, writeCache } from "./cache";

export interface ResumeListItem {
  id: string;
  filename: string;
  file_size: number;
  status: string;
  created_at: string;
}

export interface JobListItem {
  id: string;
  title: string;
  company?: string;
  description: string;
  created_at: string;
}

const RESUMES_KEY = "workspace:resumes";
const JOBS_KEY = "workspace:jobs";
const DASHBOARD_KEY = "dashboard_overview";
const LIST_TTL_MS = 90_000;

let inflightResumes: Promise<ResumeListItem[]> | null = null;
let inflightJobs: Promise<JobListItem[]> | null = null;

export function getCachedResumes(): ResumeListItem[] | null {
  return readCache<ResumeListItem[]>(RESUMES_KEY, LIST_TTL_MS);
}

export function getCachedJobs(): JobListItem[] | null {
  return readCache<JobListItem[]>(JOBS_KEY, LIST_TTL_MS);
}

export async function fetchResumes(forceRefresh = false): Promise<ResumeListItem[]> {
  if (!forceRefresh) {
    const cached = getCachedResumes();
    if (cached) return cached;
  }

  if (!inflightResumes) {
    inflightResumes = api
      .get<{ items: ResumeListItem[] }>("/resume/list")
      .then((res) => {
        const items = res.items ?? [];
        writeCache(RESUMES_KEY, items);
        return items;
      })
      .finally(() => {
        inflightResumes = null;
      });
  }

  return inflightResumes;
}

export async function fetchJobs(forceRefresh = false): Promise<JobListItem[]> {
  if (!forceRefresh) {
    const cached = getCachedJobs();
    if (cached) return cached;
  }

  if (!inflightJobs) {
    inflightJobs = api
      .get<{ items: JobListItem[] }>("/job/list")
      .then((res) => {
        const items = res.items ?? [];
        writeCache(JOBS_KEY, items);
        return items;
      })
      .finally(() => {
        inflightJobs = null;
      });
  }

  return inflightJobs;
}

export function invalidateResumesCache(): void {
  inflightResumes = null;
  removeCache(RESUMES_KEY);
  removeCache(DASHBOARD_KEY);
}

export function invalidateJobsCache(): void {
  inflightJobs = null;
  removeCache(JOBS_KEY);
  removeCache(DASHBOARD_KEY);
}
