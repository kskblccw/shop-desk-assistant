import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api";
import type { Status } from "../types";
import {
  IconBell,
  IconBook,
  IconChat,
  IconDashboard,
  IconPlay,
  IconSettings,
  IconSparkles,
  IconStop,
  IconWechat,
} from "./icons";
import { Toaster, toast } from "./toast";
import { AccountSwitcher } from "./AccountSwitcher";
import { Spinner } from "./ui";

const NAV = [
  { to: "/", label: "概览", icon: IconDashboard, desc: "运行状态与今日数据" },
  { to: "/knowledge", label: "知识库", icon: IconBook, desc: "文档入库与召回测试" },
  { to: "/conversations", label: "会话", icon: IconChat, desc: "好友消息与回复记录" },
  { to: "/escalations", label: "转本人", icon: IconBell, desc: "AI 答不了时的通知记录" },
  { to: "/debug", label: "调试", icon: IconSparkles, desc: "沙盒预演与实时日志" },
  { to: "/settings", label: "设置", icon: IconSettings, desc: "人设、模型与通道配置" },
];

export default function Layout() {
  const location = useLocation();
  const [status, setStatus] = useState<Status | null>(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const data = await api.status();
      setStatus(data);
    } catch {
      /* 网络异常时保留上一次状态 */
    }
  };

  useEffect(() => {
    let active = true;
    const tick = async () => {
      try {
        const data = await api.status();
        if (active) setStatus(data);
      } catch {
        /* 网络异常时保留上一次状态 */
      }
    };
    tick();
    const timer = window.setInterval(tick, 12000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [location.pathname]);

  const current = NAV.find((item) => (item.to === "/" ? location.pathname === "/" : location.pathname.startsWith(item.to)));
  const online = Boolean(status?.worker.online);
  const pending = status?.escalations.pending ?? 0;
  const alerts = status?.alerts ?? [];
  const scriptRunning = Boolean(status?.worker_process.running);

  const toggleScript = async () => {
    setBusy(true);
    try {
      const result = scriptRunning ? await api.workerStop() : await api.workerStart();
      toast(result.message || (scriptRunning ? "已停止" : "已启动"), "ok");
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen text-slate-800">
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 flex-col border-r border-slate-200/70 bg-white/80 px-4 py-6 backdrop-blur-xl lg:flex">
        <div className="flex items-center gap-3 px-2">
          <span className="flex h-10 w-10 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 to-teal-600 text-white shadow-lift">
            <IconWechat size={22} />
          </span>
          <div>
            <p className="text-sm font-semibold tracking-tight text-slate-900">微信 AI 助手</p>
            <p className="text-[11px] text-slate-400">clawbot · 自动回复控制台</p>
          </div>
        </div>

        <nav className="mt-8 flex flex-1 flex-col gap-1">
          {NAV.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) =>
                  `group flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition ${
                    isActive
                      ? "bg-brand-50 font-medium text-brand-700"
                      : "text-slate-500 hover:bg-slate-100 hover:text-slate-800"
                  }`
                }
              >
                <Icon size={18} />
                <span className="flex-1">{item.label}</span>
                {item.to === "/escalations" && pending > 0 ? (
                  <span className="rounded-full bg-rose-500 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                    {pending}
                  </span>
                ) : null}
              </NavLink>
            );
          })}
        </nav>

        <div className="mt-6 rounded-2xl border border-slate-200/70 bg-gradient-to-br from-slate-50 to-white p-3.5">
          <div className="flex items-center gap-2">
            <span
              className={`h-2 w-2 rounded-full ${online ? "bg-brand-500 animate-pulse-dot" : "bg-slate-300"}`}
            />
            <p className="text-xs font-medium text-slate-700">
              {online ? "微信进程在线" : "微信进程离线"}
            </p>
          </div>
          <p className="mt-1.5 text-[11px] leading-relaxed text-slate-400">
            {online
              ? `PID ${status?.worker.pid ?? "—"} · 最近扫描 ${status?.worker.last_scan_at?.slice(11, 16) ?? "—"}`
              : status?.worker_process.running
              ? "脚本已启动，等待微信心跳…"
              : "点右上角「启动脚本」即可接管微信"}
          </p>
        </div>
      </aside>

      <div className="lg:pl-64">
        <header className="sticky top-0 z-20 border-b border-slate-200/60 bg-[#f5f7f8]/85 backdrop-blur-xl">
          <div className="flex items-center justify-between gap-4 px-5 py-4 sm:px-8">
            <div>
              <h1 className="text-lg font-semibold tracking-tight text-slate-900">
                {current?.label ?? "控制台"}
              </h1>
              <p className="text-xs text-slate-400">{current?.desc ?? "微信 AI 自动回复助手"}</p>
            </div>
            <div className="flex items-center gap-2">
              <AccountSwitcher />
              {alerts.length > 0 ? (
                <NavLink
                  to="/"
                  className="badge bg-rose-50 text-rose-600 ring-1 ring-rose-100"
                  title={alerts.map((item) => item.title).join("；")}
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-rose-500 animate-pulse-dot" />
                  {alerts.length} 项告警
                </NavLink>
              ) : null}
              <button
                onClick={toggleScript}
                disabled={busy}
                className={
                  scriptRunning
                    ? "btn-ghost px-3 py-1.5 text-xs"
                    : "btn-primary px-3 py-1.5 text-xs"
                }
                title={scriptRunning ? "停止微信自动化脚本" : "启动微信自动化脚本"}
              >
                {busy ? <Spinner className="h-3.5 w-3.5" /> : scriptRunning ? <IconStop size={14} /> : <IconPlay size={14} />}
                <span className="hidden sm:inline">{scriptRunning ? "停止脚本" : "启动脚本"}</span>
              </button>
              <span
                className={`badge hidden md:inline-flex ${
                  online ? "bg-brand-50 text-brand-700" : "bg-slate-100 text-slate-500"
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${online ? "bg-brand-500" : "bg-slate-400"}`} />
                {online ? "自动回复运行中" : "未接管微信"}
              </span>
              <span className="hidden rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-500 xl:block">
                待处理转本人 <span className="font-semibold text-slate-800">{pending}</span>
              </span>
            </div>
          </div>

          <div className="flex gap-1 overflow-x-auto px-4 pb-3 lg:hidden">
            {NAV.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.to === "/"}
                  className={({ isActive }) =>
                    `flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs ${
                      isActive ? "bg-brand-50 font-medium text-brand-700" : "text-slate-500"
                    }`
                  }
                >
                  <Icon size={14} />
                  {item.label}
                </NavLink>
              );
            })}
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1240px] px-5 py-6 sm:px-8 sm:py-8">
          <Outlet />
        </main>
      </div>
      <Toaster />
    </div>
  );
}
