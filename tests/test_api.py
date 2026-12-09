"""接口鉴权：缺少口令、错误口令、正确口令与免鉴权路径。"""

from __future__ import annotations

import httpx
import pytest
from app.db import repositories as repo
from app.services import accounts
from sqlalchemy import select


async def _no_sleep(_seconds):
    return None


async def test_api_requires_token(raw_client):
    response = await raw_client.get("/api/status")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


async def test_wrong_token_rejected(raw_client):
    response = await raw_client.get("/api/status", headers={"X-Auth-Token": "bad-token"})
    assert response.status_code == 401


async def test_valid_header_token_accepted(raw_client):
    response = await raw_client.get("/api/status", headers={"X-Auth-Token": "test-token"})
    assert response.status_code == 200


async def test_bearer_token_accepted(raw_client):
    response = await raw_client.get(
        "/api/status", headers={"Authorization": "Bearer test-token"}
    )
    assert response.status_code == 200


async def test_health_is_public(raw_client):
    assert (await raw_client.get("/api/health")).status_code == 200


@pytest.fixture
def offline_embedding(monkeypatch):
    """知识库读写不该在测试里真的调用向量化接口。"""

    async def empty_documents(_texts):
        return []

    async def empty_query(_text):
        return []

    monkeypatch.setattr("app.rag.embeddings.embed_documents", empty_documents)
    monkeypatch.setattr("app.rag.embeddings.embed_query", empty_query)


async def test_document_create_update_search_delete(client, offline_embedding):
    created = await client.post(
        "/api/knowledge/documents",
        json={"title": "临时测试", "content": "第一版内容 zzoldtoken001"},
    )
    assert created.status_code == 201
    doc_id = created.json()["document"]["id"]

    updated = await client.put(
        f"/api/knowledge/documents/{doc_id}",
        json={"title": "临时测试（已改）", "content": "第二版内容 zznewtoken002"},
    )
    assert updated.status_code == 200
    assert updated.json()["document"]["title"] == "临时测试（已改）"

    detail = await client.get(f"/api/knowledge/documents/{doc_id}")
    assert detail.status_code == 200
    assert "zznewtoken002" in detail.json()["document"]["content"]

    hits = await client.post("/api/knowledge/search", json={"query": "zznewtoken002", "top_k": 3})
    assert any("zznewtoken002" in hit["content"] for hit in hits.json()["results"])

    deleted = await client.delete(f"/api/knowledge/documents/{doc_id}")
    assert deleted.status_code == 200


async def test_update_missing_document_returns_404(client, offline_embedding):
    response = await client.put(
        "/api/knowledge/documents/does-not-exist",
        json={"title": "x", "content": "y"},
    )
    assert response.status_code == 404


async def test_embedding_failure_retries_then_degrades(client, monkeypatch):
    """向量服务首次失败时重试一次；仍失败才降级为关键词检索，并记录健康度。"""
    from app.rag import embeddings

    attempts = {"n": 0}

    async def flaky(url, key, model, texts):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise httpx.ConnectError("向量服务抖动")
        return [[0.1, 0.2] for _ in texts]

    monkeypatch.setattr(embeddings, "_embed_openai", flaky)
    monkeypatch.setattr(embeddings, "_resolve", lambda: ("openai", "http://x", "k", "m"))
    monkeypatch.setattr(embeddings.asyncio, "sleep", _no_sleep)
    embeddings._HEALTH.update({"consecutive_failures": 0, "last_error": ""})

    vectors = await embeddings.embed_documents(["a", "b"])

    assert attempts["n"] == 2
    assert len(vectors) == 2
    assert embeddings.health()["consecutive_failures"] == 0

    async def always_down(url, key, model, texts):
        raise httpx.ConnectError("向量服务不可用")

    monkeypatch.setattr(embeddings, "_embed_openai", always_down)
    assert await embeddings.embed_documents(["a"]) == []
    assert embeddings.health()["consecutive_failures"] == 1


async def test_backfill_embeddings_covers_documents_indexed_while_vector_service_down(
    db, monkeypatch
):
    """入库时向量化失败的文档，由清理任务补算向量。"""
    from app.rag import embeddings, indexer

    async def down(_texts):
        return []

    async def up(texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    monkeypatch.setattr(embeddings, "is_configured", lambda: True)
    monkeypatch.setattr(embeddings, "embed_documents", down)
    account = await accounts.active_account(db)
    document, _message = await indexer.ingest_text(
        db, account_id=account.id, title="货盘", content="卫衣现货 500 件。zzfill001"
    )
    assert await repo.list_documents_missing_embeddings(db) == [document.id]

    monkeypatch.setattr(embeddings, "embed_documents", up)
    assert await indexer.backfill_embeddings(db) == 1
    assert await repo.list_documents_missing_embeddings(db) == []
    rows = await repo.list_chunks(db, account_id=account.id)
    assert all(row[4] is not None for row in rows)


async def test_delete_account_removes_episodes_and_acks(db, monkeypatch):
    """删除账号时事件记忆和消息回执也要一并清掉，不留孤儿数据。"""
    from app.db.models import ConversationEpisode, MessageAck
    from app.services import worker_control

    async def not_running(_db):
        return False

    monkeypatch.setattr(worker_control, "stop_if_running", not_running)
    second = await accounts.create_account(db, name="第二个微信")
    conversation = await repo.get_or_create_conversation(db, "客户丁", account_id=second.id)
    await repo.add_conversation_episode(
        db,
        conversation_id=conversation.id,
        account_id=second.id,
        content="要过 100 件卫衣",
        from_message_id=1,
        to_message_id=1,
    )
    await repo.add_message_ack(
        db,
        account_id=second.id,
        conversation_id=conversation.id,
        fingerprint="f" * 64,
        action="silent",
    )

    assert await accounts.delete_account(db, second.id) is True

    assert (await db.scalars(select(ConversationEpisode))).all() == []
    assert (await db.scalars(select(MessageAck))).all() == []


def test_auto_generated_token_is_persisted(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ACCESS_TOKEN", "")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("WECHAT_CONFIG_PATH", str(tmp_path / "wechat_config.json"))

    from app.core import config, security

    config.get_settings.cache_clear()
    security.reset_cache()
    try:
        token = security.get_access_token()
        assert len(token) >= 20
        assert (tmp_path / "access_token.txt").read_text(encoding="utf-8").strip() == token
        assert security.get_access_token() == token
    finally:
        security.reset_cache()
        config.get_settings.cache_clear()
