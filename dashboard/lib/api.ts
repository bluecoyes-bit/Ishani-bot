"use client";

import type { ApiResult } from "@/types";

interface RequestOptions {
  method?: "GET" | "POST";
  body?: Record<string, unknown>;
  timeoutMs?: number;
}

const TOKEN_KEY = "ishani_dashboard_token";

// Master token handling (deployed sites are 401 without it — localhost dev
// needs none). Sources, in order: ?token= in the URL (captured once and
// stripped), then this browser's stored token.
export function getDashboardToken(): string {
  if (typeof window === "undefined") return "";
  try {
    const fromUrl = new URLSearchParams(window.location.search).get("token")?.trim();
    if (fromUrl) {
      window.localStorage.setItem(TOKEN_KEY, fromUrl);
      const clean = new URL(window.location.href);
      clean.searchParams.delete("token");
      window.history.replaceState({}, "", clean.toString());
      return fromUrl;
    }
    return window.localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setDashboardToken(token: string): void {
  try {
    if (token.trim()) window.localStorage.setItem(TOKEN_KEY, token.trim());
    else window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // storage unavailable — token just won't persist
  }
}

export function clearDashboardToken(): void {
  setDashboardToken("");
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<ApiResult<T>> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const token = getDashboardToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? 60000);
  try {
    const response = await fetch(`/api${path}`, {
      method: options.method || "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      cache: "no-store",
      signal: controller.signal,
    });
    const text = await response.text();
    let payload: unknown = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch {
        payload = null;
      }
    }
    if (!response.ok) {
      const message =
        (payload as { message?: string } | null)?.message ||
        `Request failed (${response.status})`;
      return { data: null, error: message, status: response.status };
    }
    if (payload && typeof payload === "object" && "ok" in payload) {
      const envelope = payload as { ok?: boolean; message?: string };
      if (envelope.ok === false) {
        return { data: payload as T, error: envelope.message || "Request failed", status: response.status };
      }
    }
    return { data: payload as T, error: null, status: response.status };
  } catch (error) {
    const aborted = error instanceof DOMException && error.name === "AbortError";
    const message = aborted
      ? `Request timed out — server busy ho sakta hai. Dobara try karein.`
      : error instanceof Error ? error.message : "Network error";
    return { data: null, error: `Cannot reach the bot server. ${message}`, status: 0 };
  } finally {
    clearTimeout(timer);
  }
}

export const api = {
  overview: () => apiFetch<import("@/types").OverviewPayload>("/overview"),
  groups: () => apiFetch<import("@/types").GroupsPayload>("/groups"),
  moderation: () => apiFetch<{ ok: boolean; settings: Record<string, boolean> }>("/moderation"),
  saveModeration: (body: Record<string, unknown>) =>
    apiFetch<{ ok: boolean; message?: string; settings?: Record<string, boolean> }>("/moderation", { method: "POST", body }),
  group: (id: number | string) => apiFetch<{ ok: boolean; group: import("@/types").Group }>(`/group?id=${encodeURIComponent(String(id))}`),
  members: (id: number | string) => apiFetch<import("@/types").MembersPayload>(`/group/members?id=${encodeURIComponent(String(id))}`),
  activity: () => apiFetch<{ ok: boolean; entries: import("@/types").AuditEntry[] }>("/activity"),
  owners: () => apiFetch<{ ok: boolean; owners: import("@/types").OwnerEntry[]; invitations: import("@/types").InvitationEntry[] }>("/owners"),
  users: () => apiFetch<import("@/types").UsersPayload>("/users"),
  chatHistory: (userId: number, scope: string, limit?: number) => {
    const params = [
      `user_id=${encodeURIComponent(String(userId))}`,
      `scope=${encodeURIComponent(scope)}`,
    ];
    if (limit !== undefined) params.push(`limit=${encodeURIComponent(String(limit))}`);
    return apiFetch<import("@/types").ChatHistoryPayload>(`/chats/history?${params.join("&")}`);
  },
  chatSearch: (params: { q: string; user_id?: number; limit?: number }) => {
    const query = [`q=${encodeURIComponent(params.q)}`];
    if (params.user_id !== undefined) query.push(`user_id=${encodeURIComponent(String(params.user_id))}`);
    if (params.limit !== undefined) query.push(`limit=${encodeURIComponent(String(params.limit))}`);
    return apiFetch<import("@/types").ChatSearchPayload>(`/chats/search?${query.join("&")}`);
  },
  setFullMemory: (body: { user_id: number; enabled: boolean }) =>
    apiFetch<import("@/types").FullMemoryResult>("/users/full-memory", { method: "POST", body }),
  sendUserMessage: (body: { user_id: number; text: string }) =>
    apiFetch<import("@/types").UserMessageResult>("/users/message", { method: "POST", body }),
  broadcastTemplates: () =>
    apiFetch<import("@/types").BroadcastTemplatesPayload>("/users/templates"),
  addBroadcastTemplate: (body: { name: string; text: string }) =>
    apiFetch<import("@/types").BroadcastTemplatesPayload>("/users/templates", { method: "POST", body }),
  removeBroadcastTemplate: (body: { id: string }) =>
    apiFetch<import("@/types").BroadcastTemplatesPayload>("/users/templates/remove", { method: "POST", body }),
  broadcastUsers: (body: { user_ids: number[] | "all_started"; message: string; template_id?: string }) =>
    apiFetch<import("@/types").UserBroadcastResult>("/users/broadcast", { method: "POST", body, timeoutMs: 300000 }),
  trainingExamples: (status?: string, limit?: number) => {
    const query = [];
    if (status) query.push(`status=${encodeURIComponent(status)}`);
    if (limit !== undefined) query.push(`limit=${encodeURIComponent(String(limit))}`);
    return apiFetch<import("@/types").TrainingExamplesPayload>(`/training/examples${query.length ? `?${query.join("&")}` : ""}`);
  },
  trainingSettings: () => apiFetch<{ ok: boolean; auto_capture: boolean; message?: string }>("/training/settings"),
  setTrainingSettings: (body: { auto_capture: boolean }) =>
    apiFetch<{ ok: boolean; auto_capture: boolean; message?: string }>("/training/settings", { method: "POST", body }),
  addTrainingExample: (body: { user_text: string; model_reply: string; first_name?: string }) =>
    apiFetch<import("@/types").TrainingMutationResult>("/training/add", { method: "POST", body }),
  approveTrainingExample: (id: string) =>
    apiFetch<import("@/types").TrainingMutationResult>("/training/status", { method: "POST", body: { id, status: "approved" } }),
  rejectTrainingExample: (id: string) =>
    apiFetch<import("@/types").TrainingMutationResult>("/training/status", { method: "POST", body: { id, status: "rejected" } }),
  deleteTrainingExample: (id: string) =>
    apiFetch<import("@/types").TrainingMutationResult>("/training/delete", { method: "POST", body: { id } }),
  exportTraining: (status?: string) =>
    apiFetch<{ ok: boolean; format: string; count: number; content: string; message?: string }>(`/training/export${status ? `?status=${encodeURIComponent(status)}` : ""}`),
  mongoOverview: () => apiFetch<import("@/types").MongoOverviewPayload>("/mongo/overview"),
  inviteOwner: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; token?: string; expires_at?: string; message?: string }>("/owners/invite", { method: "POST", body }),
  verifyGroup: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; message?: string }>("/owners/verify", { method: "POST", body }),
  schedule: () => apiFetch<{ ok: boolean; items: import("@/types").ScheduledItem[] }>("/schedule"),
  addSchedule: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; id?: string; message?: string; note?: string }>("/schedule", { method: "POST", body }),
  removeSchedule: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; message?: string }>("/schedule/remove", { method: "POST", body }),
  groupAction: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; verified?: boolean; action?: string; result?: string; note?: string; message?: string }>("/group/action", { method: "POST", body }),
  removeGroup: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; message?: string }>("/group/remove", { method: "POST", body }),
  broadcast: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; sent?: number; failed?: number; results?: Array<{ group_id: number; ok: boolean; error?: string }>; message?: string }>("/broadcast", { method: "POST", body, timeoutMs: 300000 }),
  groupMentionBroadcast: (body: { group_id: number; message: string; button_text: string; button_url: string }) =>
    apiFetch<{ ok: boolean; group_id?: number; known_members?: number; mentioned?: number; batches?: Array<{ ok: boolean; mentions: number; error?: string }>; message?: string }>("/group/mention-broadcast", { method: "POST", body, timeoutMs: 300000 }),
  tagAll: (groupId: string | number, body: { text: string; button_label?: string }) =>
    apiFetch<{ ok: boolean; group_id?: number; known_members?: number; tagged?: number; mentioned?: number; messages?: number; batches?: Array<{ ok: boolean; mentions?: number; chars?: number; error?: string }>; message?: string }>(`/groups/${groupId}/tag-all`, { method: "POST", body, timeoutMs: 240000 }),
  syncMembers: (groupId: string | number) =>
    apiFetch<{ ok: boolean; synced?: number; added?: number; known?: number; message?: string }>(`/groups/${groupId}/sync-members`, { method: "POST", body: {}, timeoutMs: 300000 }),
  saveMtprotoConfig: (body: { api_id: string; api_hash?: string }) =>
    apiFetch<{ ok: boolean; mtproto_api_id?: string; mtproto_has_hash?: boolean; message?: string }>("/mtproto/config", { method: "POST", body }),
  groupSettings: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; message?: string }>("/group/settings", { method: "POST", body }),
  aiHistory: () => apiFetch<{ ok: boolean; messages: import("@/types").ChatTurn[] }>("/ai/history"),
  aiChat: (body: Record<string, unknown>) => apiFetch<import("@/types").ChatPayload>("/ai/chat", { method: "POST", body }),
  tasks: () => apiFetch<{ ok: boolean; tasks: import("@/types").TaskRecord[] }>("/tasks"),
  task: (id: string) => apiFetch<{ ok: boolean; task: import("@/types").TaskRecord }>(`/tasks?id=${encodeURIComponent(id)}`),
  lessons: () => apiFetch<{ ok: boolean; lessons: string[]; link_controls: Record<string, unknown> }>("/lessons"),
  addLesson: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; lessons?: string[]; message?: string }>("/lessons", { method: "POST", body }),
  config: () => apiFetch<{ ok: boolean; endpoint?: string; model?: string; has_key?: boolean; mtproto_api_id?: string; mtproto_has_hash?: boolean; message?: string }>("/config"),
  saveConfig: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; message?: string; model?: string }>("/config", { method: "POST", body }),
  testConfig: (body: Record<string, unknown>) => apiFetch<{ ok: boolean; message?: string }>("/test", { method: "POST", body }),
};
