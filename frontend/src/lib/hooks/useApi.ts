"use client";

import useSWR, { mutate } from "swr";
import { getToken, clearToken } from "@/lib/auth";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

async function fetcher(url: string) {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const res = await fetch(`${API_BASE}${url}`, { headers });
  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") window.location.href = "/login";
    throw new Error("Session expired");
  }
  if (!res.ok) throw new Error(`API error: ${res.status}`);
  return res.json();
}

// ── Immutable data (never revalidate) ─────────────────────────────────────

/** Fetch a completed review — immutable once done. */
export function useReview(projectId: string | null, reviewId: string | null) {
  return useSWR(
    projectId && reviewId ? `/api/projects/${projectId}/review/${reviewId}` : null,
    fetcher,
    { revalidateOnFocus: false, revalidateIfStale: false, dedupingInterval: 3600000 },
  );
}

/** Venue areas — static reference data. */
export function useVenueAreas() {
  return useSWR("/api/venues/areas", fetcher, {
    revalidateOnFocus: false, revalidateIfStale: false, dedupingInterval: 86400000,
  });
}

/** Venue types for an area — static reference data. */
export function useVenueTypes(area: string | null) {
  return useSWR(
    area ? `/api/venues/types?area=${encodeURIComponent(area)}` : null,
    fetcher,
    { revalidateOnFocus: false, revalidateIfStale: false, dedupingInterval: 86400000 },
  );
}

// ── Semi-static data (revalidate in background) ──────────────────────────

/** List all projects for current user (writing + research). */
export function useProjects() {
  return useSWR("/api/projects", fetcher, {
    revalidateOnFocus: true, dedupingInterval: 600000,
  });
}

/** List all reviews for current user (dashboard). */
export function useReviews() {
  return useSWR("/api/reviews", fetcher, {
    revalidateOnFocus: true, dedupingInterval: 120000,
  });
}

/** List review projects (source="review") with aggregated review info. */
export function useReviewProjects() {
  return useSWR("/api/review-projects", fetcher, {
    revalidateOnFocus: true, dedupingInterval: 120000,
  });
}

/** List reviews for a specific project. */
export function useProjectReviews(projectId: string | null) {
  return useSWR(
    projectId ? `/api/projects/${projectId}/reviews` : null,
    fetcher,
    // Reviews complete asynchronously, so the list must refresh when the user
    // returns to the history tab — otherwise a completed review keeps showing
    // as "running / no score" until a hard refresh.
    { revalidateOnFocus: true, dedupingInterval: 30000 },
  );
}

/** File tree for a project. */
export function useFileTree(projectId: string | null) {
  return useSWR(
    projectId ? `/api/projects/${projectId}/files` : null,
    fetcher,
    { revalidateOnFocus: true, dedupingInterval: 120000 },
  );
}

/** Version history for a project. */
export function useVersionHistory(projectId: string | null) {
  return useSWR(
    projectId ? `/api/projects/${projectId}/history` : null,
    fetcher,
    { revalidateOnFocus: false, dedupingInterval: 300000 },
  );
}

/** Comments for a project. */
export function useComments(projectId: string | null) {
  return useSWR(
    projectId ? `/api/projects/${projectId}/comments` : null,
    fetcher,
    { revalidateOnFocus: true, dedupingInterval: 60000 },
  );
}

/** Project members. */
export function useProjectMembers(projectId: string | null) {
  return useSWR(
    projectId ? `/api/projects/${projectId}/members` : null,
    fetcher,
    { revalidateOnFocus: false, dedupingInterval: 300000 },
  );
}

/** Project invitations. */
export function useProjectInvitations(projectId: string | null) {
  return useSWR(
    projectId ? `/api/projects/${projectId}/invitations` : null,
    fetcher,
    { revalidateOnFocus: false, dedupingInterval: 300000 },
  );
}

/** Chat messages for a project. */
export function useChatMessages(projectId: string | null) {
  return useSWR(
    projectId ? `/api/projects/${projectId}/chat/messages` : null,
    fetcher,
    { revalidateOnFocus: false, dedupingInterval: 120000 },
  );
}

/** Shared projects. */
export function useSharedProjects() {
  return useSWR("/api/projects?shared=true", fetcher, {
    revalidateOnFocus: true, dedupingInterval: 600000,
  });
}

// ── Cache invalidation helpers ────────────────────────────────────────────

export function invalidateProjects() { mutate("/api/projects"); }
export function invalidateReviews() { mutate("/api/reviews"); }
export function invalidateReviewProjects() { mutate("/api/review-projects"); }
export function invalidateProjectReviews(pid: string) { mutate(`/api/projects/${pid}/reviews`); }
export function invalidateFileTree(pid: string) { mutate(`/api/projects/${pid}/files`); }
export function invalidateVersionHistory(pid: string) { mutate(`/api/projects/${pid}/history`); }
export function invalidateComments(pid: string) { mutate(`/api/projects/${pid}/comments`); }
export function invalidateProjectMembers(pid: string) { mutate(`/api/projects/${pid}/members`); }
export function invalidateProjectInvitations(pid: string) { mutate(`/api/projects/${pid}/invitations`); }
export function invalidateChatMessages(pid: string) { mutate(`/api/projects/${pid}/chat/messages`); }
