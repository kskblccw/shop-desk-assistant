export type Status = {
  account: { id: string; name: string; wechat_id: string };
  alerts: { level: string; code: string; title: string; detail: string }[];
  worker_process: { running: boolean; pid: number | null; python_exists: boolean };
  worker: {
    online: boolean;
    heartbeat_at: string | null;
    pid: number | null;
    wechat_ok: boolean | null;
    last_scan_at: string | null;
    sends_today: number;
    last_error: string;
  };
  llm: { configured: boolean; model: string; api_base: string };
  vector: { configured: boolean; provider: string; model: string };
  clawbot: {
    enabled: boolean;
    logged_in: boolean;
    connected: boolean;
    polling: boolean;
    bot_id: string;
    owner_user_id: string;
    base_url: string;
    saved_at: string;
    last_poll_at: string;
    last_message_at: string;
    last_error: string;
    login_pending: boolean;
    files_dir: string;
  };
  knowledge: {
    documents: number;
    enabled_documents: number;
    chunks: number;
    chars: number;
    sources: Record<string, number>;
  };
  escalations: { pending: number; resolved: number; total: number };
  messages: { incoming_today: number; replied_today: number; incoming_total: number };
  watch: { dirs: string[]; last_scan_at: string | null };
  wechat: { whitelist_mode: boolean; whitelist: string[]; blacklist: string[] };
};

export type AccountItem = {
  id: string;
  name: string;
  wechat_id: string;
  note: string;
  active: boolean;
  documents: number;
  conversations: number;
  pending_escalations: number;
  created_at: string;
};

export type WorkerProcess = {
  running: boolean;
  pid: number | null;
  started_at?: string;
  python: string;
  python_exists: boolean;
  script: string;
  script_exists: boolean;
  log_path: string;
  log_tail: string;
  message?: string;
};

export type WorkerWindowState = {
  found: boolean;
  state: "hidden" | "shown" | "minimized" | "missing";
  rect: number[] | null;
};

export type WorkerWindowToggle = {
  ok: boolean;
  state: "hidden" | "shown";
  rect: number[];
  message: string;
};

export type Document = {
  id: string;
  title: string;
  source: string;
  source_ref: string;
  doc_type: string;
  enabled: boolean;
  chunk_count: number;
  char_count: number;
  preview: string;
  created_at: string;
  updated_at: string;
};

export type DocumentDetail = Document & { content: string };

export type IngestEvent = {
  id: number;
  file_name: string;
  file_path: string;
  status: string;
  message: string;
  trigger: string;
  created_at: string;
};

export type SearchHit = {
  chunk_id: number;
  document_id: string;
  title: string;
  content: string;
  score: number;
  sources: string[];
  created_at?: string | null;
};

export type Conversation = {
  id: string;
  contact: string;
  auto_reply: boolean;
  last_message_at: string | null;
  message_count: number;
};

export type Message = {
  id: number;
  role: string;
  content: string;
  image_count: number;
  decision: string;
  created_at: string;
};

export type ConversationMemory = {
  summary: string;
  updated_at: string | null;
  compressed_count: number;
  until_message_id: number;
};

export type ConversationEpisode = {
  id: number;
  content: string;
  created_at: string | null;
  indexed: boolean;
};

export type Escalation = {
  id: string;
  conversation_id: string;
  contact: string;
  question: string;
  reason: string;
  trigger: string;
  confidence: number;
  status: string;
  notify_status: string;
  notify_detail: string;
  created_at: string;
  resolved_at: string | null;
};

export type WechatConfig = Record<string, any>;
