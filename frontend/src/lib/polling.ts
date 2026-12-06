import { api } from "./api";

export interface TaskStatusResponse<T = Record<string, unknown>> {
  task_id: string;
  state: "PENDING" | "PROGRESS" | "SUCCESS" | "FAILURE" | string;
  progress: number;
  message: string;
  result?: T;
  error?: string;
}

export interface PollTaskOptions {
  onProgress?: (progress: number, message: string, state: string) => void;
  signal?: AbortSignal;
  maxAttempts?: number;
}

const CACHE_PREFIX = "smarthire_cache:";

function getPollDelay(attempt: number): number {
  if (attempt < 3) return 800;
  if (attempt < 8) return 1400;
  return 2200;
}

function sleepWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Polling aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Polling aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

/**
 * Poll a backend Celery task endpoint with adaptive backoff and abort support.
 */
export async function pollTaskStatus<T = Record<string, unknown>>(
  endpoint: string,
  options: PollTaskOptions = {}
): Promise<TaskStatusResponse<T>> {
  const { onProgress, signal, maxAttempts = 90 } = options;

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    if (signal?.aborted) {
      throw new DOMException("Polling aborted", "AbortError");
    }

    const status = await api.get<TaskStatusResponse<T>>(endpoint);
    onProgress?.(status.progress ?? 0, status.message ?? "", status.state);

    if (status.state === "SUCCESS") {
      return status;
    }
    if (status.state === "FAILURE") {
      throw new Error(status.error || status.message || "Task failed");
    }

    await sleepWithAbort(getPollDelay(attempt), signal);
  }

  throw new Error("This task is taking longer than expected. Please check back in a moment.");
}

export function readCache<T>(key: string, maxAgeMs = 120_000): T | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(`${CACHE_PREFIX}${key}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { ts: number; data: T };
    if (Date.now() - parsed.ts > maxAgeMs) {
      sessionStorage.removeItem(`${CACHE_PREFIX}${key}`);
      return null;
    }
    return parsed.data;
  } catch {
    return null;
  }
}

export function writeCache<T>(key: string, data: T): void {
  if (typeof window === "undefined") return;
  try {
    sessionStorage.setItem(
      `${CACHE_PREFIX}${key}`,
      JSON.stringify({ ts: Date.now(), data })
    );
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

export function removeCache(key: string): void {
  if (typeof window === "undefined") return;
  try {
    sessionStorage.removeItem(`${CACHE_PREFIX}${key}`);
  } catch {
    // Ignore storage errors
  }
}

export function clearAppCache(): void {
  if (typeof window === "undefined") return;
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < sessionStorage.length; i++) {
      const key = sessionStorage.key(i);
      if (key && key.startsWith(CACHE_PREFIX)) {
        keysToRemove.push(key);
      }
    }
    for (const key of keysToRemove) {
      sessionStorage.removeItem(key);
    }
  } catch {
    // Ignore storage errors
  }
}
