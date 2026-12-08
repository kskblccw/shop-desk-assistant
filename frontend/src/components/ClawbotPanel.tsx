import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { toast } from "../components/toast";
import { QrCode } from "../components/QrCode";
import { Badge, Card, SectionTitle, Spinner } from "../components/ui";
import { IconCheck, IconRefresh, IconSparkles } from "../components/icons";

type ClawStatus = Record<string, any>;

export function ClawbotPanel({ onChanged }: { onChanged?: () => void }) {
  const [status, setStatus] = useState<ClawStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [qrUrl, setQrUrl] = useState("");
  const [loginMessage, setLoginMessage] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const [code, setCode] = useState("");
  const timerRef = useRef<number | null>(null);
  const inFlightRef = useRef(false);

  const load = async () => {
    try {
      const data = await api.clawbotStatus();
      setStatus(data);
      if (data.logged_in) {
        setQrUrl("");
        setNeedCode(false);
      }
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    return () => {
      if (timerRef.current) window.clearInterval(timerRef.current);
    };
  }, []);

  const stopPolling = () => {
    if (timerRef.current) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  };

  const poll = async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const data = await api.clawbotLoginStatus();
      const state = String(data.status || "");
      setLoginMessage(String(data.message || ""));
      if (data.qrcode_url && data.qrcode_url !== qrUrl) setQrUrl(String(data.qrcode_url));
      if (state === "need_verifycode") setNeedCode(true);
      if (state === "confirmed") {
        stopPolling();
        setQrUrl("");
        setNeedCode(false);
        toast("clawbot 登录成功", "ok");
        await load();
        onChanged?.();
      }
      if (state === "expired" && !data.qrcode_url) {
        stopPolling();
        setQrUrl("");
        toast(String(data.message || "二维码已过期"), "err");
      }
      if (state === "binded_redirect") {
        stopPolling();
        setQrUrl("");
        toast("该微信已绑定过，无需重复登录", "info");
        await load();
      }
    } catch {
      /* 单次轮询失败忽略，下一轮继续 */
    } finally {
      inFlightRef.current = false;
    }
  };

  const startLogin = async () => {
    setBusy("start");
    try {
      const data = await api.clawbotLoginStart();
      setQrUrl(data.qrcode_url);
      setLoginMessage("请用手机微信扫描二维码");
      setNeedCode(false);
      stopPolling();
      timerRef.current = window.setInterval(poll, 2500);
      window.setTimeout(() => stopPolling(), 5 * 60 * 1000);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setBusy("");
    }
  };

  const submitCode = async () => {
    if (!code.trim()) {
      toast("请输入手机微信上显示的数字", "err");
      return;
    }
    setBusy("code");
    try {
      await api.clawbotLoginVerify(code.trim());
      setCode("");
      setNeedCode(false);
      setLoginMessage("验证码已提交，请在手机上确认");
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setBusy("");
    }
  };

  const logout = async () => {
    if (!window.confirm("确认退出 clawbot？退出后将无法自动入库手机文件，也无法发送转本人通知。")) return;
    setBusy("logout");
    try {
      await api.clawbotLogout();
      toast("已退出 clawbot", "ok");
      setQrUrl("");
      setNeedCode(false);
      await load();
      onChanged?.();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setBusy("");
    }
  };

  const testNotify = async () => {
    setBusy("notify");
    try {
      const result = await api.clawbotTestNotify();
      toast(result.ok ? "测试通知已发送到你的微信" : `发送失败：${result.detail}`, result.ok ? "ok" : "err");
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setBusy("");
    }
  };

  if (loading) {
    return (
      <Card className="card-pad">
        <div className="flex justify-center py-16 text-slate-400">
          <Spinner />
        </div>
      </Card>
    );
  }

  return (
    <Card className="card-pad">
      <SectionTitle
        title="clawbot（iLink Bot API）"
        desc="扫码登录一个微信 bot：手机发文件或文字给它 → 自动入库；转本人时用它通知你"
        action={
          status?.logged_in ? (
            <Badge tone={status?.connected ? "green" : "amber"}>
              {status?.connected ? "已连接" : "已登录，等待拉取"}
            </Badge>
          ) : (
            <Badge tone="slate">未登录</Badge>
          )
        }
      />

      {status?.logged_in ? (
        <div className="space-y-3">
          <div className="space-y-2 text-xs">
            {[
              ["Bot ID", status?.bot_id || "—"],
              ["本人微信 ID", status?.owner_user_id || "—"],
              ["接入地址", status?.base_url || "—"],
              ["最近拉取", status?.last_poll_at || "—"],
              ["最近来件", status?.last_message_at || "—"],
            ].map(([label, value]) => (
              <div key={String(label)} className="flex items-start justify-between gap-3 rounded-xl bg-slate-50 px-3 py-2.5">
                <span className="shrink-0 text-slate-500">{label}</span>
                <span className="break-all text-right font-mono text-[11px] text-slate-700">{String(value)}</span>
              </div>
            ))}
          </div>
          {status?.last_error ? (
            <p className="rounded-xl bg-rose-50 px-3 py-2.5 text-[11px] text-rose-600">{status.last_error}</p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <button className="btn-primary flex-1" disabled={busy !== ""} onClick={testNotify}>
              {busy === "notify" ? <Spinner /> : <IconSparkles size={16} />} 发测试通知给本人
            </button>
            <button className="btn-ghost" disabled={busy !== ""} onClick={logout}>
              退出登录
            </button>
          </div>
          <p className="text-[11px] leading-relaxed text-slate-400">
            文件会解密后保存到 {status?.files_dir || "data/clawbot_files"}，再自动入库；
            直接发文字也会作为笔记入库，并回你一条入库结果。只处理你本人（或白名单）发来的消息。
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          <p className="rounded-xl bg-slate-50 px-3 py-3 text-xs leading-relaxed text-slate-500">
            用手机微信扫描下方二维码，即可把「clawbot」绑定到本机。
            绑定后：手机上的资料发给它就会自动进知识库；AI 答不了需要你本人出面时，它会用这个 bot 给你发消息。
          </p>

          {qrUrl ? (
            <div className="flex flex-col items-center gap-3">
              <div className="rounded-2xl border border-slate-200 p-3">
                <QrCode value={qrUrl} size={200} />
              </div>
              <p className="text-xs text-slate-500">{loginMessage || "请用手机微信扫码"}</p>
              {needCode ? (
                <div className="w-full rounded-xl bg-amber-50 p-3">
                  <p className="mb-2 text-xs text-amber-700">请输入手机微信上显示的数字：</p>
                  <div className="flex gap-2">
                    <input
                      className="input py-2"
                      value={code}
                      onChange={(e) => setCode(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") submitCode();
                      }}
                      placeholder="6 位数字"
                    />
                    <button className="btn-primary shrink-0" disabled={busy !== ""} onClick={submitCode}>
                      {busy === "code" ? <Spinner /> : "提交"}
                    </button>
                  </div>
                </div>
              ) : null}
              <button className="btn-ghost px-3 py-1.5 text-xs" onClick={startLogin}>
                <IconRefresh size={14} /> 换一张二维码
              </button>
            </div>
          ) : (
            <button className="btn-primary w-full" disabled={busy !== ""} onClick={startLogin}>
              {busy === "start" ? <Spinner /> : <IconCheck size={16} />} 生成登录二维码
            </button>
          )}
        </div>
      )}
    </Card>
  );
}
