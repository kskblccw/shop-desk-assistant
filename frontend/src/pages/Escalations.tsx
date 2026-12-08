import { useEffect, useState } from "react";
import { api } from "../api";
import { toast } from "../components/toast";
import { Badge, Card, Empty, Spinner } from "../components/ui";
import { IconAlert, IconBell, IconCheck, IconSend } from "../components/icons";
import type { Escalation } from "../types";
import { formatTime } from "../utils";

const TRIGGER_LABEL: Record<string, { label: string; tone: string }> = {
  rule: { label: "对方点名找本人", tone: "violet" },
  ai: { label: "AI 判断答不了", tone: "amber" },
  error: { label: "流程异常", tone: "rose" },
};

const NOTIFY_LABEL: Record<string, { label: string; tone: string }> = {
  sent: { label: "已通知本人", tone: "green" },
  failed: { label: "通知失败", tone: "rose" },
  pending: { label: "待通知", tone: "slate" },
};

export default function Escalations() {
  const [items, setItems] = useState<Escalation[]>([]);
  const [stats, setStats] = useState({ pending: 0, resolved: 0, total: 0 });
  const [tab, setTab] = useState<"pending" | "resolved" | "all">("pending");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");

  const load = async (next = tab) => {
    setLoading(true);
    try {
      const data = await api.escalations(next === "all" ? "" : next);
      setItems(data.items);
      setStats(data.stats);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load(tab);
  }, [tab]);

  const act = async (key: string, fn: () => Promise<string>) => {
    setBusy(key);
    try {
      toast(await fn(), "ok");
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-3">
        <Card className="card-pad">
          <p className="text-xs text-slate-500">待处理</p>
          <p className="mt-1.5 text-2xl font-semibold text-rose-600">{stats.pending}</p>
          <p className="mt-1 text-[11px] text-slate-400">这些好友当前由你本人接管</p>
        </Card>
        <Card className="card-pad">
          <p className="text-xs text-slate-500">已处理</p>
          <p className="mt-1.5 text-2xl font-semibold text-slate-900">{stats.resolved}</p>
          <p className="mt-1 text-[11px] text-slate-400">处理后可恢复 AI 自动回复</p>
        </Card>
        <Card className="card-pad">
          <p className="text-xs text-slate-500">累计转本人</p>
          <p className="mt-1.5 text-2xl font-semibold text-slate-900">{stats.total}</p>
          <p className="mt-1 text-[11px] text-slate-400">只统计真正需要你出面的消息</p>
        </Card>
      </div>

      <Card>
        <div className="card-pad">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex gap-1 rounded-xl bg-slate-100/70 p-1">
              {(
                [
                  ["pending", `待处理 ${stats.pending}`],
                  ["resolved", `已处理 ${stats.resolved}`],
                  ["all", "全部"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  onClick={() => setTab(key)}
                  className={`tab ${tab === key ? "tab-active" : ""}`}
                >
                  {label}
                </button>
              ))}
            </div>
            <p className="text-[11px] text-slate-400">
              转本人后该好友会自动加入黑名单，原微信自动化层不再回复他；处理完点「移出黑名单」即可恢复
            </p>
          </div>

          {loading ? (
            <div className="flex justify-center py-14 text-slate-400">
              <Spinner />
            </div>
          ) : items.length === 0 ? (
            <Empty
              title={tab === "pending" ? "没有待处理的转本人" : "暂无记录"}
              hint="当 AI 拿不准答案、或对方明确要求找你本人时，会在这里生成记录并通知你。"
            />
          ) : (
            <div className="space-y-3">
              {items.map((item) => {
                const trigger = TRIGGER_LABEL[item.trigger] || { label: item.trigger, tone: "slate" };
                const notify = NOTIFY_LABEL[item.notify_status] || NOTIFY_LABEL.pending;
                return (
                  <div
                    key={item.id}
                    className="rounded-2xl border border-slate-100 bg-white p-4 transition hover:border-slate-200"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="flex items-start gap-3">
                        <span
                          className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${
                            item.status === "pending" ? "bg-rose-50 text-rose-500" : "bg-slate-100 text-slate-400"
                          }`}
                        >
                          {item.status === "pending" ? <IconBell size={19} /> : <IconCheck size={19} />}
                        </span>
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <p className="text-sm font-semibold text-slate-900">{item.contact}</p>
                            <Badge tone={trigger.tone}>{trigger.label}</Badge>
                            <Badge tone={notify.tone}>{notify.label}</Badge>
                            {item.confidence > 0 ? (
                              <span className="text-[11px] text-slate-400">
                                置信度 {(item.confidence * 100).toFixed(0)}%
                              </span>
                            ) : null}
                          </div>
                          <p className="mt-1.5 max-w-3xl text-sm leading-relaxed text-slate-600">
                            {item.question || "[图片消息]"}
                          </p>
                          <p className="mt-1 text-xs text-slate-400">
                            原因：{item.reason} · {formatTime(item.created_at)}
                            {item.notify_detail ? ` · ${item.notify_detail}` : ""}
                          </p>
                          {item.status === "pending" ? (
                            <p className="mt-1 text-[11px] text-rose-500">
                              已自动加入黑名单，AI 不会再回复该好友
                            </p>
                          ) : null}
                        </div>
                      </div>

                      {item.status === "pending" ? (
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            className="btn-ghost px-3 py-1.5 text-xs"
                            disabled={busy !== ""}
                            onClick={() =>
                              act(`notify-${item.id}`, async () => {
                                const result = await api.resendNotify(item.id);
                                return result.ok ? "通知已重新发送" : `发送失败：${result.detail}`;
                              })
                            }
                          >
                            {busy === `notify-${item.id}` ? <Spinner /> : <IconSend size={14} />} 重发通知
                          </button>
                          <button
                            className="btn-ghost px-3 py-1.5 text-xs"
                            disabled={busy !== ""}
                            onClick={() =>
                              act(`resolve-${item.id}`, async () => {
                                await api.resolveEscalation(item.id, false);
                                return "已标记处理（仍保留在黑名单中）";
                              })
                            }
                          >
                            仅标记已处理
                          </button>
                          <button
                            className="btn-primary px-3 py-1.5 text-xs"
                            disabled={busy !== ""}
                            onClick={() =>
                              act(`resume-${item.id}`, async () => {
                                const result = await api.resumeAutoReply(item.id);
                                return `已将【${result.contact}】移出黑名单并恢复自动回复`;
                              })
                            }
                          >
                            <IconCheck size={14} /> 我回完了，移出黑名单
                          </button>
                        </div>
                      ) : (
                        <span className="badge bg-slate-100 text-slate-500">
                          <IconAlert size={13} /> 已处理
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}
