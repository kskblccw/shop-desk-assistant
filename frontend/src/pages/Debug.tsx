import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { toast } from "../components/toast";
import { Badge, Card, SectionTitle, Spinner } from "../components/ui";
import { IconRefresh, IconSparkles } from "../components/icons";
import type { SearchHit } from "../types";

type Preview = {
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
};

export default function Debug() {
  const [contact, setContact] = useState("测试好友");
  const [text, setText] = useState("口语课一课时多少钱？");
  const [result, setResult] = useState<Preview | null>(null);
  const [testing, setTesting] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const [auto, setAuto] = useState(true);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadLogs = async () => {
    try {
      const data = await api.logs(200);
      setLogs(data.lines);
    } catch {
      /* 日志服务异常时静默 */
    }
  };

  useEffect(() => {
    loadLogs();
    if (!auto) return;
    const timer = window.setInterval(loadLogs, 4000);
    return () => window.clearInterval(timer);
  }, [auto]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs.length]);

  const run = async () => {
    if (!text.trim()) {
      toast("先写一句对方会说的话", "err");
      return;
    }
    setTesting(true);
    try {
      setResult(await api.preview(contact || "测试好友", text.trim()));
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className="grid gap-5 xl:grid-cols-2">
      <Card className="card-pad">
        <SectionTitle
          title="模拟对话"
          desc="复刻线上链路（门禁 → 决策 → 按需检索 → 质检 → 重写），但不发微信、不转本人、不写会话记录"
        />
        <div className="space-y-3">
          <div>
            <label className="label">好友备注名（决定人设）</label>
            <input className="input" value={contact} onChange={(e) => setContact(e.target.value)} />
          </div>
          <div>
            <label className="label">对方发来的消息</label>
            <textarea
              className="input min-h-[90px] resize-y leading-relaxed"
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </div>
          <button className="btn-primary w-full" disabled={testing} onClick={run}>
            {testing ? <Spinner /> : <IconSparkles size={16} />} 模拟一次回复
          </button>
        </div>

        {result ? (
          <div className="mt-5 space-y-3">
            {!result.ok ? (
              <div className="rounded-xl bg-rose-50 px-3 py-3 text-xs text-rose-600">
                {result.error || "调用失败"}
              </div>
            ) : (
              <>
                <div className="flex items-center gap-2">
                  <Badge
                    tone={
                      result.decision === "answer"
                        ? "green"
                        : result.decision === "silent"
                        ? "slate"
                        : "amber"
                    }
                  >
                    {result.decision === "answer"
                      ? "会直接回复"
                      : result.decision === "silent"
                      ? "不会回复（静默）"
                      : "不会回复，转本人"}
                  </Badge>
                  {typeof result.confidence === "number" ? (
                    <span className="text-[11px] text-slate-400">
                      置信度 {(result.confidence * 100).toFixed(0)}%
                    </span>
                  ) : null}
                </div>
                {result.reply ? (
                  <div className="ml-auto max-w-[85%] rounded-2xl rounded-tr-sm bg-brand-500 px-4 py-2.5 text-sm text-white">
                    {result.reply}
                  </div>
                ) : null}
                <p className="text-xs text-slate-500">判断依据：{result.reason || "—"}</p>

                {result.steps && result.steps.length > 0 ? (
                  <div>
                    <p className="mb-1.5 text-xs font-medium text-slate-500">
                      决策轨迹（{result.steps.length} 步）
                    </p>
                    <div className="space-y-1.5 rounded-xl bg-slate-50 p-3">
                      {result.steps.map((item, index) => (
                        <div key={index} className="flex gap-2 text-[11px] leading-relaxed">
                          <span className="shrink-0 font-mono text-slate-400">
                            {index + 1}.
                          </span>
                          <span className="shrink-0 font-medium text-slate-600">
                            {item.step}
                          </span>
                          <span className="text-slate-500">{item.detail}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}
              </>
            )}

            <div>
              <p className="mb-1.5 text-xs font-medium text-slate-500">
                本次召回片段（{result.knowledge.length}）
              </p>
              {result.knowledge.length === 0 ? (
                <p className="rounded-xl bg-amber-50 px-3 py-2.5 text-[11px] text-amber-600">
                  没有召回任何知识片段，因此具体事实类问题会被判定为答不了。
                </p>
              ) : (
                <div className="space-y-2">
                  {result.knowledge.map((hit) => (
                    <div key={hit.chunk_id} className="rounded-xl border border-slate-100 p-2.5">
                      <div className="flex items-center justify-between">
                        <p className="text-[11px] font-medium text-slate-700">{hit.title}</p>
                        <span className="text-[10px] text-slate-400">{hit.score.toFixed(3)}</span>
                      </div>
                      <p className="mt-1 line-clamp-3 text-[11px] leading-relaxed text-slate-500">{hit.content}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : null}
      </Card>

      <Card className="flex flex-col overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
          <div>
            <h2 className="text-[15px] font-semibold tracking-tight text-slate-900">运行日志</h2>
            <p className="mt-0.5 text-xs text-slate-400">data/attendant.log 尾部 200 行</p>
          </div>
          <div className="flex items-center gap-2">
            <label className="flex cursor-pointer items-center gap-1.5 text-xs text-slate-500">
              <input
                type="checkbox"
                checked={auto}
                onChange={(e) => setAuto(e.target.checked)}
                className="h-3.5 w-3.5 accent-emerald-500"
              />
              自动刷新
            </label>
            <button className="btn-ghost px-2.5 py-1.5 text-xs" onClick={loadLogs}>
              <IconRefresh size={14} />
            </button>
          </div>
        </div>
        <div className="h-[64vh] overflow-y-auto bg-slate-950 px-4 py-3 font-mono text-[11px] leading-relaxed text-slate-300">
          {logs.length === 0 ? (
            <p className="text-slate-600">（暂无日志）</p>
          ) : (
            logs.map((line, index) => (
              <p
                key={index}
                className={
                  line.includes("ERROR")
                    ? "text-rose-400"
                    : line.includes("WARNING")
                    ? "text-amber-300"
                    : line.includes("✅")
                    ? "text-emerald-400"
                    : ""
                }
              >
                {line}
              </p>
            ))
          )}
          <div ref={bottomRef} />
        </div>
      </Card>
    </div>
  );
}
