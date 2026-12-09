"""决策链路端到端：生成 → 独立质检 → 重写 / 转本人。

用假 LLM 按调用类型返回不同结果（生成侧 / 质检侧），验证落库与副作用。
"""

from __future__ import annotations

import json
from datetime import timedelta

from app.agents.graph import normalize_queries
from app.agents.guard import message_fingerprint
from app.db import repositories as repo
from app.db.models import utcnow
from app.db.session import session_factory
from app.rag.retriever import Hit, _rrf_fuse_groups, format_context
from app.services import account_config, accounts, notifier, wechat_reply
from app.services import status as status_service
from sqlalchemy import text

PASS_EVAL = {"passed": True, "score": 0.9, "issues": [], "suggestion": ""}
FAIL_EVAL = {
    "passed": False,
    "score": 0.3,
    "issues": ["价格没有出现在参考资料里"],
    "suggestion": "只按知识库的价格回答，没有依据就说去确认",
}


def _mock_llm(monkeypatch, replies, evals=None) -> dict:
    """replies 是生成侧按顺序返回的 JSON，evals 是质检侧按顺序返回的 JSON。"""
    if isinstance(replies, dict):
        replies = [replies]
    if evals is None:
        evals = [PASS_EVAL]
    if isinstance(evals, dict):
        evals = [evals]

    calls = {"generate": 0, "evaluate": 0}

    async def fake_chat_completion(messages, **_kwargs):
        system = str(messages[0].get("content") or "")
        if "质检员" in system:
            index = min(calls["evaluate"], len(evals) - 1)
            calls["evaluate"] += 1
            return json.dumps(evals[index], ensure_ascii=False)
        index = min(calls["generate"], len(replies) - 1)
        calls["generate"] += 1
        return json.dumps(replies[index], ensure_ascii=False)

    monkeypatch.setattr("app.services.llm.chat_completion", fake_chat_completion)
    return calls


def _mock_embeddings(monkeypatch) -> None:
    async def empty_documents(_texts):
        return []

    async def empty_query(_text):
        return []

    monkeypatch.setattr("app.rag.embeddings.embed_documents", empty_documents)
    monkeypatch.setattr("app.rag.embeddings.embed_query", empty_query)


ANSWER = {
    "need_reply": True,
    "need_knowledge": False,
    "decision": "answer",
    "reply": "这款卫衣现货有黑色，5 件起批",
    "confidence": 0.9,
    "reason": "直接回答",
}


async def test_answer_path_returns_reply(db, monkeypatch):
    _mock_embeddings(monkeypatch)
    calls = _mock_llm(monkeypatch, ANSWER)
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="卫衣有黑色吗"
    )

    assert result["action"] == "reply"
    assert "黑色" in result["reply"]
    assert calls == {"generate": 1, "evaluate": 1}


async def test_silent_path_skips_evaluation(db, monkeypatch):
    _mock_embeddings(monkeypatch)
    calls = _mock_llm(
        monkeypatch,
        {
            "need_reply": False,
            "decision": "silent",
            "reply": "",
            "reason": "收尾应答",
            "confidence": 0.8,
        },
    )
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="好的，谢谢啦"
    )

    assert result["action"] == "silent"
    assert calls["evaluate"] == 0


async def test_escalate_path_notifies_and_blacklists(db, monkeypatch):
    _mock_embeddings(monkeypatch)
    _mock_llm(
        monkeypatch,
        {
            "need_reply": True,
            "decision": "escalate",
            "reply": "",
            "reason": "问的是没有依据的价格",
            "confidence": 0.2,
        },
    )

    async def fake_notify(_contact, _question, _reason):
        return True, "mocked"

    monkeypatch.setattr("app.services.notifier.notify_owner", fake_notify)
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="39 能压到 30 吗"
    )

    assert result["action"] == "silent"
    config = await account_config.load_config(db, account.id)
    assert "测试客户" in config["blacklist"]


async def test_duplicate_message_is_swallowed(db, monkeypatch):
    _mock_embeddings(monkeypatch)
    _mock_llm(monkeypatch, ANSWER)
    account = await accounts.active_account(db)

    first = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="有现货吗"
    )
    second = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="有现货吗"
    )

    assert first["action"] == "reply"
    assert second["action"] == "silent"
    assert second.get("duplicate") is True


async def test_llm_failure_stays_silent_and_does_not_blacklist(db, monkeypatch):
    """模型服务故障不是客户答不了：静默、不拉黑、不通知、不登记回执。"""
    _mock_embeddings(monkeypatch)

    async def broken(*_args, **_kwargs):
        from app.services.llm import LLMError

        raise LLMError("模拟超时")

    monkeypatch.setattr("app.services.llm.chat_completion", broken)

    async def fake_notify(*_args):
        raise AssertionError("模型故障时不应通知本人")

    monkeypatch.setattr("app.services.notifier.notify_owner", fake_notify)
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="这个款多少钱"
    )

    assert result["action"] == "silent"
    assert result.get("retryable") is True
    config = await account_config.load_config(db, account.id)
    assert "测试客户" not in config["blacklist"]
    # 不落消息、不留回执：模型恢复后同一条消息可以重新处理
    conversation = (await repo.list_conversations(db, account_id=account.id))[0]
    assert conversation["message_count"] == 0
    assert (
        await repo.has_message_ack(
            db, conversation["id"], message_fingerprint("测试客户", "这个款多少钱", []),
            ttl_seconds=1800,
        )
        is False
    )


async def test_unparsable_output_is_a_system_failure(db, monkeypatch):
    """模型没按 JSON 输出时同样按系统故障处理，不拉黑。"""
    _mock_embeddings(monkeypatch)

    async def plain_text(*_args, **_kwargs):
        return "抱歉，我无法回答这个问题"

    monkeypatch.setattr("app.services.llm.chat_completion", plain_text)
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="这个款多少钱"
    )

    assert result["action"] == "silent"
    assert result.get("retryable") is True
    config = await account_config.load_config(db, account.id)
    assert "测试客户" not in config["blacklist"]


async def test_same_text_sent_again_later_is_processed(db, monkeypatch):
    """同一句话超过去重有效期后再发，要重新处理，不能因为旧回执撞唯一约束而报错。"""
    _mock_embeddings(monkeypatch)
    calls = _mock_llm(monkeypatch, ANSWER)
    account = await accounts.active_account(db)

    first = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="有现货吗"
    )
    # 把回执时间拨到去重有效期之外（旧回执要 48 小时后才清理）
    await db.execute(
        text("UPDATE message_acks SET created_at = :t"),
        {"t": utcnow() - timedelta(hours=2)},
    )
    await db.commit()
    second = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="有现货吗"
    )
    third = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="有现货吗"
    )

    assert first["action"] == "reply"
    assert second["action"] == "reply"
    assert second.get("retryable") is not True
    # 新回执已刷新时间：紧接着的重复上报重新被吞掉
    assert third["action"] == "silent"
    assert third.get("duplicate") is True
    assert calls["generate"] == 2


async def test_reply_failure_flow_exception_does_not_blacklist(db, monkeypatch):
    """编排流程抛异常属于系统故障：不拉黑、不通知。"""
    _mock_embeddings(monkeypatch)

    async def broken(*_args, **_kwargs):
        raise RuntimeError("图执行异常")

    monkeypatch.setattr("app.agents.graph.get_graph", broken)
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="这个款多少钱"
    )

    assert result["action"] == "silent"
    assert result.get("retryable") is True
    config = await account_config.load_config(db, account.id)
    assert "测试客户" not in config["blacklist"]


async def test_failed_notify_is_scheduled_for_retry(db, monkeypatch):
    """拉黑已生效但通知没发出去：记录失败状态并安排补发。"""
    _mock_embeddings(monkeypatch)
    _mock_llm(monkeypatch, {"need_reply": True, "decision": "escalate", "reply": "", "reason": "没依据"})
    scheduled: list[str] = []

    async def failed_notify(*_args):
        return False, "clawbot 未登录"

    monkeypatch.setattr("app.services.notifier.notify_owner", failed_notify)
    monkeypatch.setattr("app.services.notifier.schedule_retry", scheduled.append)
    account = await accounts.active_account(db)

    await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="这个款多少钱"
    )

    items = await repo.list_escalations(db, account_id=account.id)
    assert len(items) == 1
    assert items[0]["notify_status"] == "failed"
    assert scheduled == [items[0]["id"]]

    # 补发成功后状态改回已送达，首页告警随之消失
    async def ok_notify(*_args):
        return True, "mocked"

    monkeypatch.setattr("app.services.notifier.notify_owner", ok_notify)
    assert await notifier.retry_notify(items[0]["id"]) is True
    items = await repo.list_escalations(db, account_id=account.id)
    assert items[0]["notify_status"] == "sent"


async def test_status_alerts_on_failed_notify(db, monkeypatch):
    _mock_embeddings(monkeypatch)
    account = await accounts.active_account(db)
    conversation = await repo.get_or_create_conversation(db, "客户丙", account_id=account.id)
    escalation = await repo.create_escalation(
        db,
        account_id=account.id,
        conversation_id=conversation.id,
        contact="客户丙",
        question="多少钱",
        reason="没依据",
        trigger="ai",
        confidence=0.5,
    )
    await repo.update_escalation_notify(db, escalation.id, status="failed", detail="未登录")

    snapshot = await status_service.snapshot(db)

    codes = [alert["code"] for alert in snapshot["alerts"]]
    assert "escalation_notify_failed" in codes


async def test_image_only_failure_stays_silent(db, monkeypatch):
    """纯图片/表情包且模型看不了图时静默处理，不能因此把客户拉黑。"""
    _mock_embeddings(monkeypatch)

    async def broken(*_args, **_kwargs):
        from app.services.llm import LLMError

        raise LLMError("模型不支持图片输入")

    monkeypatch.setattr("app.services.llm.chat_completion", broken)
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db,
        account_id=account.id,
        contact="测试客户",
        text="",
        images=["data:image/png;base64,aaa"],
    )

    assert result["action"] == "silent"
    config = await account_config.load_config(db, account.id)
    assert "测试客户" not in config["blacklist"]


async def test_retrieval_loop_runs_exactly_once(db, monkeypatch):
    """决策层申请检索后必须回到决策层，且第二次不能再触发检索。"""
    _mock_embeddings(monkeypatch)
    calls = _mock_llm(
        monkeypatch,
        [
            {
                "need_reply": True,
                "need_knowledge": True,
                "decision": "answer",
                "reply": "",
                "search_query": "秋季连帽卫衣批发价",
                "confidence": 0.8,
            },
            {
                "need_reply": True,
                "need_knowledge": True,
                "decision": "answer",
                "reply": "卫衣 5 件起批，100 件以上 35 元",
                "search_query": "再查一次",
                "confidence": 0.9,
            },
        ],
    )
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="卫衣100件什么价"
    )

    assert calls == {"generate": 2, "evaluate": 1}
    assert result["action"] == "reply"
    assert "35" in result["reply"]


async def test_evaluate_rejects_then_regenerates(db, monkeypatch):
    _mock_embeddings(monkeypatch)
    calls = _mock_llm(
        monkeypatch,
        [
            {
                "need_reply": True,
                "decision": "answer",
                "reply": "100 件以上 28 元",
                "confidence": 0.9,
            },
            {
                "need_reply": True,
                "decision": "answer",
                "reply": "100 件以上 35 元，具体看款",
                "confidence": 0.9,
            },
        ],
        evals=[FAIL_EVAL, PASS_EVAL],
    )
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="卫衣100件什么价"
    )

    assert calls == {"generate": 2, "evaluate": 2}
    assert result["action"] == "reply"
    assert "35" in result["reply"]


async def test_evaluate_rejects_twice_escalates(db, monkeypatch):
    _mock_embeddings(monkeypatch)
    calls = _mock_llm(
        monkeypatch,
        [
            {"need_reply": True, "decision": "answer", "reply": "100 件 28 元", "confidence": 0.9},
            {"need_reply": True, "decision": "answer", "reply": "那就 28 元吧", "confidence": 0.9},
        ],
        evals=[FAIL_EVAL, FAIL_EVAL],
    )

    async def fake_notify(_contact, _question, _reason):
        return True, "mocked"

    monkeypatch.setattr("app.services.notifier.notify_owner", fake_notify)
    account = await accounts.active_account(db)

    result = await wechat_reply.handle_incoming(
        db, account_id=account.id, contact="测试客户", text="卫衣100件什么价"
    )

    assert calls == {"generate": 2, "evaluate": 2}
    assert result["action"] == "silent"
    config = await account_config.load_config(db, account.id)
    assert "测试客户" in config["blacklist"]


def test_normalize_queries_supports_three_shapes():
    """模型可能给数组、给字符串，或用旧的单个 search_query。"""
    assert normalize_queries(["卫衣现货", "卫衣价格"], "") == ["卫衣现货", "卫衣价格"]
    assert normalize_queries("卫衣现货", "") == ["卫衣现货"]
    assert normalize_queries(None, "卫衣现货") == ["卫衣现货"]
    assert normalize_queries(["卫衣现货", "卫衣现货"], "") == ["卫衣现货"]
    assert len(normalize_queries(["1", "2", "3", "4"], "")) == 3


def test_rrf_multi_query_keeps_hits_from_every_query():
    """多 query 召回：每个 query 独有的命中都不能被另一个 query 挤掉。"""

    def hit(chunk_id: int) -> Hit:
        return Hit(chunk_id, "doc", "标题", "内容", 1.0, ("keyword",))

    hits = _rrf_fuse_groups(
        [
            ("keyword", [hit(1), hit(2)]),
            ("keyword", [hit(2), hit(3)]),
        ],
        limit=3,
    )
    ids = [item.chunk_id for item in hits]
    assert set(ids) == {1, 2, 3}
    assert ids[0] == 2


def test_format_context_splits_budget_fairly():
    """三条命中共用字数预算：平分预算，且不在半句中间截断。"""
    sentence = "这款商品现货有黑色和白色可以拆分下单。"
    content = sentence * 60

    def hit(chunk_id: int) -> Hit:
        return Hit(chunk_id, "doc", "标题", content, 1.0, ("keyword",))

    context = format_context([hit(1), hit(2), hit(3)], max_chars=1800)
    blocks = context.split("\n\n---\n\n")

    assert len(blocks) == 3
    for block in blocks:
        body = block.split("\n", 1)[1]
        assert len(body) > 400
        assert body.endswith("。")
    assert len(context) <= 1800


async def test_preview_runs_online_graph_without_side_effects(client, monkeypatch):
    """预演走线上同一条图：带历史、会检索、过质检，但不落库、不转本人。"""
    async def fake(messages, **_kwargs):
        system = str(messages[0].get("content") or "")
        if "质检员" in system:
            return json.dumps({"passed": True, "score": 0.9, "issues": [], "suggestion": ""})
        if "已检索" not in system and "没有相关内容" not in system:
            return json.dumps(
                {
                    "need_reply": True,
                    "need_knowledge": True,
                    "decision": "answer",
                    "reply": "",
                    "search_queries": ["卫衣现货", "卫衣价格"],
                    "reason": "要查库存",
                    "confidence": 0.9,
                }
            )
        # 历史消息必须带进预演，否则模型会丢上下文
        assert any("上次说的那批" in str(item.get("content")) for item in messages)
        return json.dumps(
            {"need_reply": True, "decision": "answer", "reply": "卫衣黑色现货有", "reason": "答", "confidence": 0.9}
        )

    monkeypatch.setattr("app.services.llm.chat_completion", fake)

    async def no_notify(*_args):
        raise AssertionError("预演不应通知本人")

    monkeypatch.setattr("app.services.notifier.notify_owner", no_notify)

    created = await client.post(
        "/api/knowledge/documents",
        json={"title": "卫衣货盘", "content": "秋季连帽卫衣现货 500 件，批发价 35 元。zzkbtok001"},
    )
    assert created.status_code == 201

    # 先给这个好友留一条历史消息，验证预演会带上聊天记录
    async with session_factory()() as db:
        account = await accounts.active_account(db)
        conversation = await repo.get_or_create_conversation(db, "预演客户", account_id=account.id)
        await repo.add_message(db, conversation, role="user", content="上次说的那批货怎样了")

    response = await client.post(
        "/api/wechat/preview",
        json={"contact": "预演客户", "text": "卫衣黑色有现货吗", "images": []},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["decision"] == "answer"
    assert body["reply"] == "卫衣黑色现货有"
    names = [item["step"] for item in body["steps"]]
    assert names == ["guard", "decide", "retrieve", "decide", "evaluate"]
    assert any("申请检索" in item["detail"] and "卫衣价格" in item["detail"] for item in body["steps"])
    assert any(hit["content"].startswith("秋季连帽卫衣") for hit in body["knowledge"])

    async with session_factory()() as db:
        account = await accounts.active_account(db)
        assert (await repo.list_escalations(db, account_id=account.id)) == []
        config = await account_config.load_config(db, account.id)
        assert "预演客户" not in config["blacklist"]
        messages = await repo.list_messages(db, conversation.id)
        assert [(item["role"], item["content"]) for item in messages] == [
            ("user", "上次说的那批货怎样了")
        ]
