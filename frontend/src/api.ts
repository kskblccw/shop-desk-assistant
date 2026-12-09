import type {
  Conversation,
  ConversationEpisode,
  ConversationMemory,
  Document,
  Escalation,
  IngestEvent,
  Message,
  SearchHit,
  Status,
  WechatConfig,
} from "./types";

const BASE = "/api";
const TOKEN_KEY = "attendant_token";

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setToken(value: string): void {
  try {
    if (value) localStorage.setItem(TOKEN_KEY, value);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* 隐私模式下 localStorage 不可用，忽略即可 */
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {};
  if (!(init?.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const token = getToken();
  if (token) headers["X-Auth-Token"] = token;

  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { ...headers, ...((init?.headers as Record<string, string>) || {}) },
  });
  if (response.status === 401) {
    setToken("");
    window.dispatchEvent(new Event("attendant:unauthorized"));
    throw new Error("访问口令无效或已失效，请重新输入");
  }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  status: () => request<Status>("/status"),

  accounts: () => request<{ items: import("./types").AccountItem[]; active_id: string }>("/accounts"),
  createAccount: (payload: { name: string; wechat_id: string; note: string }) =>
    request<{ id: string; name: string }>("/accounts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  activateAccount: (id: string) =>
    request<{ ok: boolean; active_id: string; name: string; worker_stopped: boolean }>(
      `/accounts/${id}/activate`,
      { method: "POST" }
    ),
  deleteAccount: (id: string) => request<{ deleted: string }>(`/accounts/${id}`, { method: "DELETE" }),

  workerStatus: () => request<import("./types").WorkerProcess>("/worker/status"),
  workerStart: () => request<import("./types").WorkerProcess>("/worker/start", { method: "POST" }),
  workerStop: () => request<import("./types").WorkerProcess>("/worker/stop", { method: "POST" }),
  workerWindow: () => request<import("./types").WorkerWindowState>("/worker/window"),
  toggleWorkerWindow: () =>
    request<import("./types").WorkerWindowToggle>("/worker/window/toggle", { method: "POST" }),

  documents: (params: { keyword?: string; source?: string; page?: number; page_size?: number } = {}) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== "") query.set(key, String(value));
    });
    return request<{ total: number; items: Document[] }>(`/knowledge/documents?${query.toString()}`);
  },
  documentDetail: (id: string) =>
    request<{ document: import("./types").DocumentDetail }>(`/knowledge/documents/${id}`),
  createNote: (title: string, content: string) =>
    request<{ document: Document; message: string }>("/knowledge/documents", {
      method: "POST",
      body: JSON.stringify({ title, content }),
    }),
  upload: (files: File[]) => {
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    return request<{ results: { file: string; ok: boolean; message: string }[] }>("/knowledge/upload", {
      method: "POST",
      body: form,
    });
  },
  updateDocument: (id: string, title: string, content: string) =>
    request<{ document: Document; message: string }>(`/knowledge/documents/${id}`, {
      method: "PUT",
      body: JSON.stringify({ title, content }),
    }),
  toggleDocument: (id: string, enabled: boolean) =>
    request<{ document: Document }>(`/knowledge/documents/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),
  deleteDocument: (id: string) => request<{ deleted: string }>(`/knowledge/documents/${id}`, { method: "DELETE" }),
  search: (query: string, top_k = 4) =>
    request<{ context: string; results: SearchHit[] }>("/knowledge/search", {
      method: "POST",
      body: JSON.stringify({ query, top_k }),
    }),
  reindex: () => request<{ documents: number; chunks: number }>("/knowledge/reindex", { method: "POST" }),
  scan: () => request<{ ingested: number; failed: number; scanned: number }>("/knowledge/scan", { method: "POST" }),
  ingestEvents: (limit = 20) => request<{ items: IngestEvent[] }>(`/knowledge/ingest-events?limit=${limit}`),

  conversations: () => request<{ items: Conversation[] }>("/conversations"),
  messages: (id: string) =>
    request<{
      conversation: Conversation;
      memory: ConversationMemory;
      episodes: ConversationEpisode[];
      messages: Message[];
    }>(`/conversations/${id}/messages`),
  updateMemory: (id: string, summary: string) =>
    request<{ ok: boolean; summary: string; updated_at: string | null }>(
      `/conversations/${id}/memory`,
      { method: "PUT", body: JSON.stringify({ summary }) }
    ),
  deleteEpisode: (id: string, episodeId: number) =>
    request<{ ok: boolean }>(`/conversations/${id}/episodes/${episodeId}`, {
      method: "DELETE",
    }),
  setAutoReply: (id: string, auto_reply: boolean) =>
    request<{ id: string; auto_reply: boolean }>(`/conversations/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ auto_reply }),
    }),

  escalations: (status = "") =>
    request<{ items: Escalation[]; stats: { pending: number; resolved: number; total: number } }>(
      `/escalations?status=${status}`
    ),
  resolveEscalation: (id: string, resume = true) =>
    request<{ id: string; status: string; resumed: boolean }>(`/escalations/${id}/resolve`, {
      method: "POST",
      body: JSON.stringify({ resume }),
    }),
  resendNotify: (id: string) =>
    request<{ ok: boolean; detail: string }>(`/escalations/${id}/notify`, { method: "POST" }),
  resumeAutoReply: (id: string) =>
    request<{ ok: boolean; contact: string }>(`/escalations/${id}/resume-autoreply`, { method: "POST" }),

  wechatConfig: () => request<{ config: WechatConfig; path: string }>("/settings/wechat"),
  saveWechatConfig: (config: WechatConfig) =>
    request<{ ok: boolean; path: string }>("/settings/wechat", {
      method: "PUT",
      body: JSON.stringify({ config }),
    }),
  runtime: () => request<Record<string, any>>("/settings/runtime"),
  testLlm: () => request<{ ok: boolean; answer: string }>("/settings/test-llm", { method: "POST" }),
  testNotify: () => request<{ ok: boolean; detail: string }>("/settings/test-notify", { method: "POST" }),

  clawbotStatus: () => request<Record<string, any>>("/clawbot/status"),
  clawbotLoginStart: () =>
    request<{ qrcode_url: string; expires_in: number }>("/clawbot/login/start", { method: "POST" }),
  clawbotLoginStatus: () => request<Record<string, any>>("/clawbot/login/status"),
  clawbotLoginVerify: (code: string) =>
    request<{ ok: boolean }>("/clawbot/login/verify", {
      method: "POST",
      body: JSON.stringify({ code }),
    }),
  clawbotLogout: () => request<{ ok: boolean }>("/clawbot/logout", { method: "POST" }),
  clawbotTestNotify: () => request<{ ok: boolean; detail: string }>("/clawbot/test-notify", { method: "POST" }),

  preview: (contact: string, text: string) =>    request<{
      ok: boolean;
      error?: string;
      decision?: string;
      reply?: string;
      reason?: string;
      confidence?: number | null;
      knowledge: SearchHit[];
      steps?: { step: string; detail: string }[];
      evaluation?: {
        passed: boolean;
        score: number;
        issues: string[];
        suggestion: string;
      } | null;
    }>("/wechat/preview", {
      method: "POST",
      body: JSON.stringify({ contact, text, images: [] }),
    }),
  logs: (lines = 200) => request<{ lines: string[]; error?: string }>(`/logs?lines=${lines}`),
};

export type { Conversation, Document, Escalation, Message, SearchHit, Status, WechatConfig };
