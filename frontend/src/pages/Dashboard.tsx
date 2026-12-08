import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { toast } from "../components/toast";
import { Badge, Card, Empty, SectionTitle, Spinner, Stat } from "../components/ui";
import {
  IconAlert,
  IconBell,
  IconBook,
  IconChat,
  IconRefresh,
  IconSend,
  IconSparkles,
  IconStop,
  IconWechat,
} from "../components/icons";
import type { Conversation, Escalation, Status, WorkerWindowState } from "../types";
import { compactNumber, relativeTime } from "../utils";

function ChainRow({
  title,
  ok,
  detail,
  hint,
}: {
  title: string;
  ok: boolean;
  detail: string;
  hint?: string;
}) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-slate-100 py-3 last:border-0">
      <div className="flex items-start gap-3">
        <span
          className={`mt-1 h-2 w-2 shrink-0 rounded-full ${ok ? "bg-brand-500" : "bg-amber-400"}`}
        />
        <div>
          <p className="text-sm font-medium text-slate-800">{title}</p>
          <p className="mt-0.5 break-all text-xs text-slate-400">{detail}</p>
          {hint ? <p className="mt-1 text-xs text-amber-600">{hint}</p> : null}
        </div>
      </div>
      <Badge tone={ok ? "green" : "amber"}>{ok ? "正常" : "待配置"}</Badge>
    </div>
  );
}

export default function Dashboard() {
  const [status, setStatus] = useState<Status | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [escalations, setEscalations] = useState<Escalation[]>([]);
  const [windowState, setWindowState] = useState<WorkerWindowState | null>(null);
  const [busy, setBusy] = useState("");

  const load = async () => {
    try {
      const [statusData, convData, escData, windowData] = await Promise.all([
        api.status(),
        api.conversations(),
        api.escalations("pending"),
        api.workerWindow().catch(() => null),
      ]);
      setStatus(statusData);
      setConversations(convData.items.slice(0, 5));
      setEscalations(escData.items.slice(0, 4));
      setWindowState(windowData);
    } catch (error) {
      toast((error as Error).message, "err");
    }
  };

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 15000);
    return () => window.clearInterval(timer);
  }, []);

  const run = async (key: string, action: () => Promise<string>) => {
    setBusy(key);
    try {
      toast(await action(), "ok");
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setBusy("");
    }
  };

  const workerOnline = Boolean(status?.worker.online);
  const llmReady = Boolean(status?.llm.configured);
  const alerts = status?.alerts ?? [];
  const scriptRunning = Boolean(status?.worker_process.running);

  return (
    <div className="space-y-6">
      {alerts.length > 0 ? (
        <div className="space-y-2">
          {alerts.slice(0, 4).map((alert) => (
            <div
              key={alert.code}
              className={`flex flex-wrap items-center gap-3 rounded-2xl border px-4 py-3 text-sm ${
                alert.level === "error"
                  ? "border-rose-200 bg-rose-50/70 text-rose-700"
                  : "border-amber-200 bg-amber-50/70 text-amber-800"
              }`}
            >
              <IconAlert size={18} />
              <span className="flex-1">
                <span className="font-medium">{alert.title}</span>
                <span className="ml-2 opacity-80">{alert.detail}</span>
              </span>
              <Link
                to="/settings"
                className={`rounded-lg bg-white px-3 py-1.5 text-xs font-medium ring-1 ${
                  alert.level === "error" ? "text-rose-600 ring-rose-200" : "text-amber-700 ring-amber-200"
                }`}
              >
                去处理
              </Link>
            </div>
          ))}
        </div>
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat
          label="微信进程"
          value={workerOnline ? "在线" : "离线"}
          hint={
            workerOnline
              ? `PID ${status?.worker.pid ?? "—"} · 最近扫描 ${status?.worker.last_scan_at?.slice(11, 19) ?? "—"}`
              : "运行 worker/main.py 后自动接管"
          }
          icon={<IconWechat size={20} />}
          tone={workerOnline ? "green" : "slate"}
        />
        <Stat
          label="今日收到"
          value={status?.messages.incoming_today ?? 0}
          hint={`累计 ${compactNumber(status?.messages.incoming_total ?? 0)} 条好友消息`}
          icon={<IconChat size={20} />}
          tone="blue"
        />
        <Stat
          label="今日已自动回复"
          value={status?.messages.replied_today ?? 0}
          hint={`近 1 小时发送 ${status?.worker.sends_today ?? 0} 条`}
          icon={<IconSend size={20} />}
          tone="green"
        />
        <Stat
          label="待处理转本人"
          value={status?.escalations.pending ?? 0}
          hint={`累计转本人 ${status?.escalations.total ?? 0} 次`}
          icon={<IconBell size={20} />}
          tone={status?.escalations.pending ? "rose" : "slate"}
        />
      </div>

      <div className="grid gap-5 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <div className="card-pad">
            <SectionTitle title="链路自检" desc="四个环节都正常时，AI 才会真正替你回复微信" />
            <ChainRow
              title="大模型"
              ok={llmReady}
              detail={
                llmReady
                  ? `${status?.llm.model} · ${status?.llm.api_base}`
                  : "在「设置 → 微信与 AI」填写 api_base / api_key / model"
              }
              hint={llmReady ? undefined : "未配置时所有消息都会直接转本人，不会乱答"}
            />
            <ChainRow
              title="知识库检索"
              ok={(status?.knowledge.enabled_documents ?? 0) > 0}
              detail={`${status?.knowledge.enabled_documents ?? 0} 篇启用文档 · ${status?.knowledge.chunks ?? 0} 个切片 · ${compactNumber(
                status?.knowledge.chars ?? 0
              )} 字`}
              hint={
                (status?.knowledge.enabled_documents ?? 0) === 0
                  ? "知识库为空时，具体事实类问题会一律转本人"
                  : undefined
              }
            />
            <ChainRow
              title="向量语义召回"
              ok={Boolean(status?.vector.configured)}
              detail={
                status?.vector.configured
                  ? "已配置 embedding，语义召回与关键词召回双路融合"
                  : "未配置 embedding，当前仅用 BM25 关键词召回（小知识库足够）"
              }
            />
            <ChainRow
              title="clawbot 转本人通道"
              ok={Boolean(status?.clawbot.connected)}
              detail={
                status?.clawbot.logged_in
                  ? `${status?.clawbot.bot_id} · 最近拉取 ${status?.clawbot.last_poll_at?.slice(11, 19) || "—"}`
                  : "在「设置 → 转本人通道」扫码登录 iLink bot"
              }
              hint={
                status?.clawbot.logged_in
                  ? status?.clawbot.last_error || undefined
                  : "未登录时转本人只会落库记录，手机文件也不会自动入库"
              }
            />
            <ChainRow
              title="手机文件自动入库"
              ok={true}
              detail={`clawbot 实时接收 + ${status?.watch.dirs.length ?? 0} 个兜底目录 · 最近扫描 ${
                status?.watch.last_scan_at?.slice(11, 19) ?? "—"
              }`}
            />
          </div>
        </Card>

        <Card>
          <div className="card-pad">
            <SectionTitle title="快捷操作" desc="常用维护动作" />
            <div className="space-y-2.5">
              <button
                className={scriptRunning ? "btn-danger w-full justify-start" : "btn-primary w-full justify-start"}
                disabled={busy !== ""}
                onClick={() =>
                  run("script", async () => {
                    const result = scriptRunning ? await api.workerStop() : await api.workerStart();
                    return result.message || (scriptRunning ? "微信脚本已停止" : "微信脚本已启动");
                  })
                }
              >
                {busy === "script" ? (
                  <Spinner />
                ) : scriptRunning ? (
                  <IconStop size={16} />
                ) : (
                  <IconRefresh size={16} />
                )}{" "}
                {scriptRunning ? "停止微信脚本" : "启动微信脚本"}
              </button>
              <button
                className="btn-ghost w-full justify-start"
                disabled={busy !== "" || !windowState?.found}
                title={windowState?.found ? "" : "未检测到微信窗口，请先打开微信"}
                onClick={() =>
                  run("window", async () => {
                    const result = await api.toggleWorkerWindow();
                    return result.message || (result.state === "hidden" ? "微信已隐藏至离屏" : "微信已还原到桌面");
                  })
                }
              >
                {busy === "window" ? <Spinner /> : <IconWechat size={16} />}{" "}
                {windowState?.state === "hidden" ? "召唤微信回桌面" : "隐藏微信至离屏"}
              </button>
              <button
                className="btn-ghost w-full justify-start"
                disabled={busy !== ""}
                onClick={() =>
                  run("scan", async () => {
                    const result = await api.scan();
                    return `扫描完成：新入库 ${result.ingested} 个，失败 ${result.failed} 个`;
                  })
                }
              >
                {busy === "scan" ? <Spinner /> : <IconRefresh size={16} />} 立即扫描手机来件
              </button>
              <button
                className="btn-ghost w-full justify-start"
                disabled={busy !== ""}
                onClick={() =>
                  run("reindex", async () => {
                    const result = await api.reindex();
                    return `重建完成：${result.documents} 篇 / ${result.chunks} 个切片`;
                  })
                }
              >
                {busy === "reindex" ? <Spinner /> : <IconBook size={16} />} 重建知识库索引
              </button>
              <button
                className="btn-ghost w-full justify-start"
                disabled={busy !== ""}
                onClick={() =>
                  run("llm", async () => {
                    const result = await api.testLlm();
                    return `模型连通正常：${result.answer}`;
                  })
                }
              >
                {busy === "llm" ? <Spinner /> : <IconSparkles size={16} />} 测试大模型连通
              </button>
              <button
                className="btn-ghost w-full justify-start"
                disabled={busy !== ""}
                onClick={() =>
                  run("notify", async () => {
                    const result = await api.testNotify();
                    return result.ok ? "测试通知已发给本人" : `通知失败：${result.detail}`;
                  })
                }
              >
                {busy === "notify" ? <Spinner /> : <IconBell size={16} />} 给本人发测试通知
              </button>
            </div>
            <p className="mt-4 rounded-xl bg-slate-50 px-3 py-2.5 text-[11px] leading-relaxed text-slate-400">
              发送节流、拟人延迟、白名单与图片/语音识别仍然由原微信自动化层控制，
              可在「设置 → 微信与 AI」里调整。
            </p>
          </div>
        </Card>
      </div>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card>
          <div className="card-pad">
            <SectionTitle
              title="最近会话"
              desc="AI 与好友的最新往来"
              action={
                <Link to="/conversations" className="text-xs font-medium text-brand-600 hover:text-brand-700">
                  查看全部 →
                </Link>
              }
            />
            {conversations.length === 0 ? (
              <Empty title="还没有会话记录" hint="worker 上线并收到好友消息后，这里会出现往来记录。" />
            ) : (
              <div className="divide-y divide-slate-100">
                {conversations.map((item) => (
                  <Link
                    key={item.id}
                    to="/conversations"
                    className="flex items-center gap-3 py-3 transition hover:opacity-80"
                  >
                    <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-100 text-sm font-medium text-slate-500">
                      {item.contact.slice(0, 1)}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium text-slate-800">{item.contact}</p>
                      <p className="text-xs text-slate-400">
                        {item.message_count} 条消息 · {relativeTime(item.last_message_at)}
                      </p>
                    </div>
                    {item.auto_reply ? (
                      <Badge tone="green">自动回复</Badge>
                    ) : (
                      <Badge tone="slate">已暂停</Badge>
                    )}
                  </Link>
                ))}
              </div>
            )}
          </div>
        </Card>

        <Card>
          <div className="card-pad">
            <SectionTitle
              title="最近转本人"
              desc="AI 没有回答，改为通知你本人，并把该好友加入黑名单"
              action={
                <Link to="/escalations" className="text-xs font-medium text-brand-600 hover:text-brand-700">
                  去处理 →
                </Link>
              }
            />
            {escalations.length === 0 ? (
              <Empty title="暂无待处理" hint="AI 拿不准或对方点名找你时，会在这里留下记录。" />
            ) : (
              <div className="space-y-3">
                {escalations.map((item) => (
                  <div key={item.id} className="rounded-xl border border-slate-100 bg-slate-50/60 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-medium text-slate-800">{item.contact}</p>
                      <span className="text-[11px] text-slate-400">{relativeTime(item.created_at)}</span>
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs text-slate-500">{item.question || "[图片消息]"}</p>
                    <p className="mt-1.5 text-[11px] text-amber-600">{item.reason}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
