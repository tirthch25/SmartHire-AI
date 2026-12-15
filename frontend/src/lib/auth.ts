/**
 * SmartHire AI — Auth helpers (client-side)
 * Thin wrappers around the API client for all auth operations.
 */

import { api, setTokens, clearTokens } from "@/lib/api";
import { clearAppCache, readCache, removeCache, writeCache } from "@/lib/cache";

const USER_CACHE_KEY = "user";
const USER_CACHE_TTL_MS = 5 * 60 * 1000;
let inflightMeRequest: Promise<User> | null = null;

export type UserRole = "user" | "admin" | "developer";

export interface User {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  role?: UserRole;
  created_at: string;
}

export function isPrivilegedRole(role?: string): boolean {
  return role === "admin" || role === "developer";
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface RegisterPayload {
  email: string;
  password: string;
  full_name: string;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

export function getCachedUser(): User | null {
  return readCache<User>(USER_CACHE_KEY, USER_CACHE_TTL_MS);
}

export function setCachedUser(user: User): void {
  writeCache(USER_CACHE_KEY, user);
}

export function clearCachedUser(): void {
  inflightMeRequest = null;
  removeCache(USER_CACHE_KEY);
}

export async function login(payload: LoginPayload): Promise<User> {
  clearAppCache();
  const tokens = await api.post<TokenResponse>("/auth/login", payload);
  setTokens(tokens.access_token, tokens.refresh_token);
  const user = await api.get<User>("/auth/me");
  setCachedUser(user);
  return user;
}

export async function register(payload: RegisterPayload): Promise<User> {
  return api.post<User>("/auth/register", payload);
}

export async function logout(): Promise<void> {
  try {
    await api.post("/auth/logout");
  } finally {
    inflightMeRequest = null;
    clearAppCache();
    clearTokens();
  }
}

export async function getMe(forceRefresh = false): Promise<User> {
  if (!forceRefresh) {
    const cached = getCachedUser();
    if (cached) return cached;
  }

  if (!inflightMeRequest) {
    inflightMeRequest = api
      .get<User>("/auth/me")
      .then((user) => {
        setCachedUser(user);
        return user;
      })
      .finally(() => {
        inflightMeRequest = null;
      });
  }

  return inflightMeRequest;
}

export function isAuthenticated(): boolean {
  if (typeof window === "undefined") return false;
  return !!localStorage.getItem("access_token");
}
