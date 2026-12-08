import { useEffect, useState } from "react";
import { api } from "../api";
import { toast } from "../components/toast";
import { Card, SectionTitle, Spinner } from "../components/ui";
import { ClawbotPanel } from "../components/ClawbotPanel";
import { IconCheck, IconPlus, IconRefresh, IconSparkles, IconTrash } from "../components/icons";

type Persona = { name: string; desc: string };

const TABS = [
  ["basic", "微信与 AI"],
  ["persona", "人设与提示词"],
  ["channel", "转本人通道"],
  ["runtime", "运行时信息"],
] as const;

export default function Settings() {
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("basic");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [raw, setRaw] = useState<any>({});
  const [configPath, setConfigPath] = useState("");
  const [runtime, setRuntime] = useState<any>(null);
  const [testing, setTesting] = useState("");

  const [apiBase, setApiBase] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("");
  const [temperature, setTemperature] = useState(0.7);
  const [whitelistMode, setWhitelistMode] = useState(true);
  const [escalationEnabled, setEscalationEnabled] = useState(true);
  const [escalateMinConfidence, setEscalateMinConfidence] = useState(0.55);
  const [whitelistText, setWhitelistText] = useState("");
  const [blacklistText, setBlacklistText] = useState("");
  const [delayMin, setDelayMin] = useState(0);
  const [delayMax, setDelayMax] = useState(0);
  const [checkInterval, setCheckInterval] = useState(0.8);
  const [rateLimit, setRateLimit] = useState(0);
  const [foregroundOnly, setForegroundOnly] = useState(true);
  const [imageVision, setImageVision] = useState(true);
  const [voiceToText, setVoiceToText] = useState(false);
  const [kbEnabled, setKbEnabled] = useState(true);
  const [kbMinScore, setKbMinScore] = useState(0.55);
  const [systemPrompt, setSystemPrompt] = useState("");
  const [escalationPrompt, setEscalationPrompt] = useState("");
  const [scenePrompt, setScenePrompt] = useState("");
  const [retrievalPrompt, setRetrievalPrompt] = useState("");
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [prefix, setPrefix] = useState("");
  const [includePrefix, setIncludePrefix] = useState(false);

  const apply = (config: any) => {
    setRaw(config);
    const openai = config.openai_api || {};
    setApiBase(openai.api_base || "");
    setApiKey(openai.api_key || "");
    setModel(openai.model || "");
    setTemperature(Number(openai.temperature ?? 0.7));
    setWhitelistMode(Boolean(config.whitelist_mode));
    setEscalationEnabled(Boolean(config.escalation_enabled ?? true));
    setEscalateMinConfidence(Number(config.escalate_min_confidence ?? 0.55));
    setWhitelistText((config.whitelist || []).join("\n"));
    setBlacklistText((config.blacklist || []).join("\n"));
    const delay = config.reply_delay_seconds;
    if (Array.isArray(delay)) {
      setDelayMin(Number(delay[0] ?? 0));
      setDelayMax(Number(delay[1] ?? 0));
    } else {
      const value = Number(delay ?? 0);
      setDelayMin(value);
      setDelayMax(value);
    }
    setCheckInterval(Number(config.check_interval_seconds ?? 0.8));
    setRateLimit(Number(config.rate_limit_1hour ?? 0));
    setForegroundOnly(Boolean(config.foreground_only ?? true));
    setImageVision(Boolean(config.enable_image_vision ?? true));
    setVoiceToText(Boolean(config.enable_voice_to_text ?? false));
    setKbEnabled(Boolean((config.knowledge_base || {}).enabled ?? true));
    setKbMinScore(Number((config.knowledge_base || {}).min_vector_score ?? 0.55));
    setSystemPrompt(String(config.system_prompt || ""));
    setEscalationPrompt(String(config.escalation_prompt || ""));
    setScenePrompt(String(config.scene_prompt || ""));
    setRetrievalPrompt(String(config.retrieval_prompt || ""));
    setPrefix(String(config.reply_prefix || ""));
    setIncludePrefix(Boolean(config.include_prefix));
    const map = config.friend_personas || {};
    setPersonas(Object.entries(map).map(([name, desc]) => ({ name, desc: String(desc) })));
  };

  const load = async () => {
    setLoading(true);
    try {
      const data = await api.wechatConfig();
      apply(data.config);
      setConfigPath(data.path);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    api.runtime().then(setRuntime).catch(() => undefined);
  }, []);

  const save = async () => {
    setSaving(true);
    try {
      const personaMap: Record<string, string> = {};
      personas.forEach((item) => {
        if (item.name.trim()) personaMap[item.name.trim()] = item.desc;
      });
      const config = {
        ...raw,
        openai_api: {
          ...(raw.openai_api || {}),
          api_base: apiBase.trim(),
          api_key: apiKey,
          model: model.trim(),
          temperature: Number(temperature),
        },
        whitelist_mode: whitelistMode,
        escalation_enabled: escalationEnabled,
        escalate_min_confidence: Number(escalateMinConfidence),
        whitelist: whitelistText
          .split("\n")
          .map((item) => item.trim())
          .filter(Boolean),
        blacklist: blacklistText
          .split("\n")
          .map((item) => item.trim())
          .filter(Boolean),
        reply_delay_seconds: delayMin === delayMax ? delayMin : [delayMin, delayMax],
        check_interval_seconds: Number(checkInterval),
        rate_limit_1hour: Number(rateLimit),
        foreground_only: foregroundOnly,
        enable_image_vision: imageVision,
        enable_voice_to_text: voiceToText,
        knowledge_base: {
          ...(raw.knowledge_base || {}),
          enabled: kbEnabled,
          min_vector_score: Number(kbMinScore),
        },
        system_prompt: systemPrompt,
        escalation_prompt: escalationPrompt,
        scene_prompt: scenePrompt,
        retrieval_prompt: retrievalPrompt,
        friend_personas: personaMap,
        reply_prefix: prefix,
        include_prefix: includePrefix,
      };
      await api.saveWechatConfig(config);
      setRaw(config);
      toast("配置已保存，worker 下个扫描周期自动生效", "ok");
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setSaving(false);
    }
  };

  const runLlmTest = async () => {
    setTesting("llm");
    try {
      const result = await api.testLlm();
      toast(`模型连通正常：${result.answer}`, "ok");
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setTesting("");
    }
  };

  if (loading) {
    return (
      <div className="flex justify-center py-20 text-slate-400">
        <Spinner />
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1 rounded-xl bg-slate-100/70 p-1">
          {TABS.map(([key, label]) => (
            <button key={key} className={`tab ${tab === key ? "tab-active" : ""}`} onClick={() => setTab(key)}>
              {label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <button className="btn-ghost" onClick={load}>
            <IconRefresh size={16} /> 重新载入
          </button>
          <button className="btn-primary" disabled={saving} onClick={save}>
            {saving ? <Spinner /> : <IconCheck size={16} />} 保存配置
          </button>
        </div>
      </div>

      {tab === "basic" ? (
        <div className="grid gap-5 xl:grid-cols-2">
          <Card className="card-pad">
            <SectionTitle title="大模型" desc="OpenAI 兼容接口，DeepSeek / 通义 / Kimi / GPT 均可" />
            <div className="space-y-4">
              <div>
                <label className="label">API Base</label>
                <input className="input" value={apiBase} onChange={(e) => setApiBase(e.target.value)} placeholder="https://api.deepseek.com/v1" />
              </div>
              <div>
                <label className="label">API Key</label>
                <input
                  className="input"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder="sk-..."
                  type="password"
                />
                <p className="mt-1 text-[11px] text-slate-400">保存后页面会显示为掩码，不会明文回显。</p>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label">模型</label>
                  <input className="input" value={model} onChange={(e) => setModel(e.target.value)} placeholder="deepseek-chat" />
                </div>
                <div>
                  <label className="label">温度 {temperature.toFixed(2)}</label>
                  <input
                    type="range"
                    min={0}
                    max={1.5}
                    step={0.05}
                    value={temperature}
                    onChange={(e) => setTemperature(Number(e.target.value))}
                    className="mt-3 w-full accent-emerald-500"
                  />
                </div>
              </div>
              <button className="btn-ghost w-full" disabled={testing !== ""} onClick={runLlmTest}>
                {testing === "llm" ? <Spinner /> : <IconSparkles size={16} />} 测试连通性
              </button>
            </div>
          </Card>

          <Card className="card-pad">
            <SectionTitle title="回复节奏与安全" desc="这些参数直接作用于原微信自动化层" />
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label">拟人延迟下限（秒）</label>
                  <input
                    type="number"
                    min={0}
                    className="input"
                    value={delayMin}
                    onChange={(e) => setDelayMin(Number(e.target.value))}
                  />
                </div>
                <div>
                  <label className="label">拟人延迟上限（秒）</label>
                  <input
                    type="number"
                    min={0}
                    className="input"
                    value={delayMax}
                    onChange={(e) => setDelayMax(Number(e.target.value))}
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label">扫描间隔（秒）</label>
                  <input
                    type="number"
                    step={0.1}
                    min={0.2}
                    className="input"
                    value={checkInterval}
                    onChange={(e) => setCheckInterval(Number(e.target.value))}
                  />
                </div>
                <div>
                  <label className="label">每小时发送上限（0 不限）</label>
                  <input
                    type="number"
                    min={0}
                    className="input"
                    value={rateLimit}
                    onChange={(e) => setRateLimit(Number(e.target.value))}
                  />
                </div>
              </div>
              <div className="space-y-2.5 rounded-xl bg-slate-50 p-3">
                {[
                  ["前台常驻模式（仅微信在前台时才发送）", foregroundOnly, setForegroundOnly],
                  ["启用转本人（答不了或被要求找本人时通知本人并拉黑）", escalationEnabled, setEscalationEnabled],
                  ["识别图片/表情包（多模态）", imageVision, setImageVision],
                  ["自动展开语音转文字", voiceToText, setVoiceToText],
                  ["启用本地知识库检索", kbEnabled, setKbEnabled],
                ].map(([label, value, setter]) => (
                  <label key={String(label)} className="flex cursor-pointer items-center justify-between gap-3 text-sm text-slate-600">
                    <span>{String(label)}</span>
                    <input
                      type="checkbox"
                      checked={Boolean(value)}
                      onChange={(e) => (setter as (value: boolean) => void)(e.target.checked)}
                      className="h-4 w-4 accent-emerald-500"
                    />
                  </label>
                ))}
              </div>
              {escalationEnabled ? (
                <div>
                  <label className="label">转本人置信度阈值（0~1，把握低于它就转本人）</label>
                  <input
                    type="number"
                    step={0.05}
                    min={0}
                    max={1}
                    className="input"
                    value={escalateMinConfidence}
                    onChange={(e) => setEscalateMinConfidence(Number(e.target.value))}
                  />
                  <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                    模型自评把握低于此值时，不自己回，改为通知本人并拉黑该好友。调高更保守（更多转本人），
                    调低更敢自己答；默认 0.55，填 0 表示只要模型给出回复就发。
                  </p>
                </div>
              ) : null}
              {kbEnabled ? (
                <div>
                  <label className="label">知识库相似度阈值（余弦，0 表示不过滤）</label>
                  <input
                    type="number"
                    step={0.05}
                    min={0}
                    max={1}
                    className="input"
                    value={kbMinScore}
                    onChange={(e) => setKbMinScore(Number(e.target.value))}
                  />
                  <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                    低于阈值的片段不会进入提示词。实测命中知识约 0.62~0.75，闲聊约 0.40~0.45，建议 0.5~0.6。
                  </p>
                </div>
              ) : null}
              <div>
                <label className="label">回复前缀（可选）</label>
                <div className="flex items-center gap-2">
                  <input className="input" value={prefix} onChange={(e) => setPrefix(e.target.value)} placeholder="[自动回复] " />
                  <label className="flex shrink-0 items-center gap-1.5 text-xs text-slate-500">
                    <input
                      type="checkbox"
                      checked={includePrefix}
                      onChange={(e) => setIncludePrefix(e.target.checked)}
                      className="h-4 w-4 accent-emerald-500"
                    />
                    启用
                  </label>
                </div>
              </div>
            </div>
          </Card>

          <Card className="card-pad xl:col-span-2">
            <SectionTitle title="好友范围" desc="白名单模式只回复名单内的好友；群聊、服务号、陌生人一律不碰" />
            <div className="grid gap-4 md:grid-cols-2">
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <label className="label mb-0">白名单（每行一个微信备注名）</label>
                  <label className="flex items-center gap-1.5 text-xs text-slate-500">
                    <input
                      type="checkbox"
                      checked={whitelistMode}
                      onChange={(e) => setWhitelistMode(e.target.checked)}
                      className="h-4 w-4 accent-emerald-500"
                    />
                    只回白名单
                  </label>
                </div>
                <textarea
                  className="input min-h-[130px] resize-y"
                  value={whitelistText}
                  onChange={(e) => setWhitelistText(e.target.value)}
                  placeholder={"张三\n李四"}
                />
              </div>
              <div>
                <label className="label">黑名单（永远不会回复；转本人会自动加入）</label>
                <textarea
                  className="input min-h-[130px] resize-y"
                  value={blacklistText}
                  onChange={(e) => setBlacklistText(e.target.value)}
                />
              </div>
            </div>
          </Card>
        </div>
      ) : null}

      {tab === "persona" ? (
        <div className="grid gap-5 xl:grid-cols-2">
          <Card className="card-pad">
            <SectionTitle title="身份提示词" desc="AI 的身份、语气和风格，决定它平时怎么说话" />
            <textarea
              className="input min-h-[220px] resize-y leading-relaxed"
              value={systemPrompt}
              onChange={(e) => setSystemPrompt(e.target.value)}
            />
            <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
              系统会自动附加当前好友、时间、场景与静默规则、知识库内容和 JSON 输出格式，不需要你写。
            </p>
          </Card>

          <Card className="card-pad">
            <SectionTitle title="转人工提示词" desc="写清楚什么情况下不回复、改为找本人" />
            <textarea
              className="input min-h-[220px] resize-y leading-relaxed"
              value={escalationPrompt}
              onChange={(e) => setEscalationPrompt(e.target.value)}
            />
            <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
              转本人会把该好友加入黑名单并通知本人；处理完在「转本人」页移出黑名单即可恢复。
              关闭「启用转本人」后，AI 不转本人、不拉黑，答不了时按静默规则处理。
            </p>
          </Card>

          <Card className="card-pad">
            <SectionTitle title="场景与静默规则" desc="告诉 AI 这是什么场景、哪些消息不用回" />
            <textarea
              className="input min-h-[220px] resize-y leading-relaxed"
              value={scenePrompt}
              onChange={(e) => setScenePrompt(e.target.value)}
            />
            <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
              换行业或换场景时改这里，例如群聊、售后、预约。留空会使用内置的微信单聊默认规则。
            </p>
          </Card>

          <Card className="card-pad">
            <SectionTitle title="知识库检索规则" desc="告诉 AI 什么情况下先查知识库再回答" />
            <textarea
              className="input min-h-[140px] resize-y leading-relaxed"
              value={retrievalPrompt}
              onChange={(e) => setRetrievalPrompt(e.target.value)}
            />
            <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
              只影响「要不要先检索」；检索条数和相似度阈值在「微信与 AI」页设置。
            </p>
          </Card>

          <Card className="card-pad xl:col-span-2">
            <SectionTitle
              title="好友专属人设"
              desc="按微信备注名匹配，未命中时使用「默认」"
              action={
                <button
                  className="btn-ghost px-3 py-1.5 text-xs"
                  onClick={() => setPersonas((items) => [...items, { name: "", desc: "" }])}
                >
                  <IconPlus size={14} /> 添加
                </button>
              }
            />
            <div className="space-y-3">
              {personas.length === 0 ? (
                <p className="rounded-xl bg-slate-50 px-3 py-6 text-center text-xs text-slate-400">
                  还没有人设，所有好友都会使用身份提示词。
                </p>
              ) : (
                personas.map((persona, index) => (
                  <div key={index} className="rounded-xl border border-slate-100 p-3">
                    <div className="flex items-center gap-2">
                      <input
                        className="input py-2 text-xs"
                        placeholder="好友备注名（或「默认」）"
                        value={persona.name}
                        onChange={(e) =>
                          setPersonas((items) =>
                            items.map((item, i) => (i === index ? { ...item, name: e.target.value } : item))
                          )
                        }
                      />
                      <button
                        className="rounded-lg p-2 text-slate-400 hover:bg-rose-50 hover:text-rose-500"
                        onClick={() => setPersonas((items) => items.filter((_, i) => i !== index))}
                      >
                        <IconTrash size={15} />
                      </button>
                    </div>
                    <textarea
                      className="input mt-2 min-h-[64px] resize-y py-2 text-xs"
                      placeholder="例如：死党互损模式，说话接地气、爱开玩笑"
                      value={persona.desc}
                      onChange={(e) =>
                        setPersonas((items) =>
                          items.map((item, i) => (i === index ? { ...item, desc: e.target.value } : item))
                        )
                      }
                    />
                  </div>
                ))
              )}
            </div>
          </Card>
        </div>
      ) : null}

      {tab === "channel" ? (
        <div className="grid gap-5 xl:grid-cols-2">
          <ClawbotPanel onChanged={() => api.runtime().then(setRuntime).catch(() => undefined)} />

          <Card className="card-pad">
            <SectionTitle title="手机文件 / 文字自动入库" desc="手机 clawbot 发来的资料自动进入知识库" />
            <div className="space-y-3 text-xs leading-relaxed text-slate-500">
              <p className="rounded-xl bg-slate-50 px-3 py-3">
                clawbot 通过 iLink 长轮询实时接收你手机发来的文件，解密后直接解析、切片、建立索引；
                直接发文字也会作为一条笔记入库，并回你一条入库结果。支持 txt / md / csv / docx / pdf。
              </p>
              <div>
                <p className="mb-1 font-medium text-slate-600">兜底投递目录</p>
                <div className="space-y-1">
                  {(runtime?.watch_dirs || []).map((dir: string) => (
                    <p key={dir} className="break-all rounded-lg bg-white px-2.5 py-1.5 font-mono text-[11px] ring-1 ring-slate-100">
                      {dir}
                    </p>
                  ))}
                </div>
                <p className="mt-1.5 text-[11px] text-slate-400">
                  不方便走微信时，把文件丢进上面任意目录也会自动入库。
                </p>
              </div>
              <p className="rounded-xl bg-amber-50 px-3 py-2.5 text-amber-700">
                转本人后该好友会立即加入黑名单（见「微信与 AI」页），原微信自动化层不再扫描和回复他；
                在处理完转本人记录里点「移出黑名单」即可恢复。触发阈值在「微信与 AI」页调整。
              </p>
            </div>
          </Card>
        </div>
      ) : null}

      {tab === "runtime" ? (
        <div className="grid gap-5 xl:grid-cols-2">
          <Card className="card-pad">
            <SectionTitle title="运行路径" desc="排查问题时最常看的信息" />
            <div className="space-y-2 text-xs">
              {[
                ["当前微信账号", runtime?.account?.name],
                ["数据目录", runtime?.data_dir],
                ["微信配置", runtime?.wechat_config || configPath],
                ["历史窗口", `${runtime?.history_window ?? 10} 条`],
                ["转本人阈值", `置信度 < ${runtime?.escalate_min_confidence ?? 0.55}`],
                ["召回 TopK", `${runtime?.rag_top_k ?? 4} 段`],
                ["黑名单人数", `${(runtime?.blacklist || []).length} 人`],
                ["worker 解释器", runtime?.worker?.python],
                ["worker 脚本", runtime?.worker?.script],
                ["清理周期", `${runtime?.maintenance?.interval_minutes ?? 360} 分钟`],
                ["clawbot 文件保留", `${runtime?.maintenance?.clawbot_file_days ?? 7} 天`],
                ["检索日志保留", `${runtime?.maintenance?.retrieval_log_days ?? 30} 天`],
              ].map(([label, value]) => (
                <div key={String(label)} className="flex items-start justify-between gap-3 rounded-xl bg-slate-50 px-3 py-2.5">
                  <span className="shrink-0 text-slate-500">{label}</span>
                  <span className="break-all text-right font-mono text-[11px] text-slate-700">{String(value ?? "—")}</span>
                </div>
              ))}
            </div>
          </Card>

          <Card className="card-pad">
            <SectionTitle title="配置来源" desc="修改 .env 后需要重启后端服务" />
            <div className="space-y-2.5 text-xs leading-relaxed text-slate-500">
              <p>· 大模型配置以本页保存的为准（按微信账号隔离）；页面留空时才回落到 .env 的 LLM_API_BASE / LLM_API_KEY / LLM_MODEL。</p>
              <p>· 转本人通知依赖 clawbot：在「转本人通道」里扫码登录后即可发送，未登录时只记录不发送。</p>
              <p>· 向量检索需要在 .env 配置 EMBEDDING_API_BASE / EMBEDDING_MODEL，未配置时自动只用 BM25。</p>
              <p>· 微信收发的所有行为（OCR、点击、粘贴、回车）完全由 vendor/wechat_bot 原版代码执行。</p>
              <div className="pt-2">
                <button className="btn-ghost w-full" onClick={() => api.runtime().then(setRuntime).catch(() => undefined)}>
                  <IconRefresh size={16} /> 刷新运行时信息
                </button>
              </div>
            </div>
          </Card>
        </div>
      ) : null}
    </div>
  );
}
