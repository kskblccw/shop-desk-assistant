"""全局配置：唯一入口。微信配置（页面保存）> .env > 默认值。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = BACKEND_DIR.parent
DEFAULT_DATA_DIR = ROOT_DIR / "data"
DEFAULT_WECHAT_CONFIG = ROOT_DIR / "vendor" / "wechat_bot" / "wechat_config_dev.json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "dev"
    api_prefix: str = "/api"
    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = 8787

    # 控制台访问口令：留空时首次启动自动生成并写入 data/access_token.txt
    access_token: str = ""

    data_dir: str = ""
    database_url: str = ""
    wechat_config_path: str = ""
    worker_heartbeat_timeout: int = 60

    # ── LangSmith 追踪（可选，默认关闭；开启后对话内容会上传到云端）─────
    langsmith_enabled: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "shop-desk-assistant"
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    # 是否把好友昵称写进 trace metadata；默认关闭，只传隐藏占位
    langsmith_include_contact: bool = False

    # LLM（留空时回落到微信配置 openai_api）
    llm_api_base: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_temperature: float = 0.7
    llm_timeout_seconds: float = 45.0
    # 整条回复链的总预算（含重试、质检、重写）。超过后不再发起新的模型调用，
    # 保证后端一定在 worker 的 ATTENDANT_TIMEOUT 之前返回结果。
    agent_budget_seconds: float = 75.0
    history_window: int = 20

    # ── 会话记忆压缩 ────────────────────────────────────────────────────────
    # 只把最近 history_window 条原文发给模型；更早的消息压缩成长期记忆。
    # 一次至少压缩 memory_compress_batch 条，避免每来一条消息就调用一次模型。
    memory_compress_batch: int = 10
    memory_summary_max_chars: int = 500

    embedding_provider: str = "openai"  # openai | dashscope
    embedding_api_base: str = ""
    embedding_api_key: str = ""
    embedding_model: str = ""
    embedding_dim: int = 1024
    embedding_timeout_seconds: float = 30.0

    rag_top_k: int = 4
    rag_candidates: int = 12
    rag_rrf_k: int = 10
    rag_vector_weight: float = 2.0
    rag_keyword_weight: float = 1.0
    rag_max_context_chars: int = 2200
    rag_min_score: float = 0.0
    # 向量余弦相似度阈值：低于该值的片段不进入提示词，避免把无关内容当成知识库依据。
    # 0 表示不过滤；实测闲聊约 0.40~0.45、命中知识约 0.62~0.75，默认取 0.55。
    rag_min_vector_score: float = 0.55

    kb_watch_dirs: str = "data/inbox"
    kb_watch_interval_seconds: int = 15
    kb_max_file_mb: int = 30

    # ── worker 脚本控制 ──────────────────────────────────────────────────────
    worker_python: str = r"D:\pycharm\condavenv\wechat_bot\python.exe"
    worker_script: str = "worker/main.py"
    # worker 等后端回复的超时；必须大于 agent_budget_seconds
    worker_timeout_seconds: int = 95

    # ── 数据清理 ────────────────────────────────────────────────────────────
    maintenance_interval_minutes: int = 360
    clawbot_file_retention_days: int = 7
    retrieval_log_retention_days: int = 30
    ingest_event_retention_days: int = 90
    # 聊天记录保留期：只删超期且不在长期记忆里的原文，0 表示永久保留
    message_retention_days: int = 180

    # ── clawbot（iLink Bot API）──────────────────────────────────────────────
    clawbot_enabled: bool = True
    ilink_base_url: str = "https://ilinkai.weixin.qq.com"
    ilink_cdn_base_url: str = "https://novac2c.cdn.weixin.qq.com/c2c"
    ilink_app_id: str = "bot"
    ilink_channel_version: str = "2.4.10"
    ilink_bot_agent: str = "wechatbot-max/1.0"
    ilink_bot_token: str = ""
    ilink_bot_id: str = ""
    ilink_owner_user_id: str = ""
    ilink_allow_from: str = ""
    ilink_long_poll_seconds: int = 30

    @property
    def data_path(self) -> Path:
        path = Path(self.data_dir).expanduser() if self.data_dir else DEFAULT_DATA_DIR
        return path.resolve()

    @property
    def wechat_config_file(self) -> Path:
        if self.wechat_config_path:
            return Path(self.wechat_config_path).expanduser().resolve()
        return DEFAULT_WECHAT_CONFIG

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        db_file = (self.data_path / "attendant.db").as_posix()
        return f"sqlite+aiosqlite:///{db_file}"

    @property
    def inbox_dir(self) -> Path:
        return self.data_path / "inbox"

    @property
    def clawbot_files_dir(self) -> Path:
        return self.data_path / "clawbot_files"

    @property
    def allow_from_list(self) -> list[str]:
        return [item.strip() for item in self.ilink_allow_from.split(",") if item.strip()]

    @property
    def watch_dirs(self) -> list[Path]:
        dirs: list[Path] = [self.inbox_dir]
        for raw in self.kb_watch_dirs.split(","):
            item = raw.strip()
            if not item:
                continue
            path = Path(item).expanduser()
            if not path.is_absolute():
                path = (ROOT_DIR / path).resolve()
            dirs.append(path)
        unique: list[Path] = []
        for path in dirs:
            if path not in unique:
                unique.append(path)
        return unique

    @property
    def max_upload_bytes(self) -> int:
        return max(1, self.kb_max_file_mb) * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
