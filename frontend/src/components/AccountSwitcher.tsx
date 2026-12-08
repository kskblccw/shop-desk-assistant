import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import { toast } from "../components/toast";
import { IconCheck, IconPlus, IconTrash } from "./icons";
import type { AccountItem } from "../types";

export function AccountSwitcher() {
  const [items, setItems] = useState<AccountItem[]>([]);
  const [open, setOpen] = useState(false);
  const [dialog, setDialog] = useState(false);
  const [name, setName] = useState("");
  const [wechatId, setWechatId] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const load = async () => {
    try {
      const data = await api.accounts();
      setItems(data.items);
    } catch {
      /* 忽略：顶部切换器失败不影响主流程 */
    }
  };

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    if (!open) return;
    const onClick = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, [open]);

  const active = items.find((item) => item.active);

  const activate = async (id: string) => {
    if (id === active?.id) {
      setOpen(false);
      return;
    }
    setBusy(true);
    try {
      const result = await api.activateAccount(id);
      if (result.worker_stopped) {
        toast(`已切换到「${result.name}」并停止脚本，请先在电脑微信切换账号，再点「启动脚本」`, "ok");
      } else {
        toast(`已切换到「${result.name}」`, "ok");
      }
      window.setTimeout(() => window.location.reload(), 1200);
    } catch (error) {
      toast((error as Error).message, "err");
      setBusy(false);
    }
  };

  const create = async () => {
    if (!name.trim()) {
      toast("请填写账号名称", "err");
      return;
    }
    setBusy(true);
    try {
      const created = await api.createAccount({
        name: name.trim(),
        wechat_id: wechatId.trim(),
        note: note.trim(),
      });
      await api.activateAccount(created.id);
      toast(`已创建并切换到「${created.name}」`, "ok");
      window.location.reload();
    } catch (error) {
      toast((error as Error).message, "err");
      setBusy(false);
    }
  };

  const remove = async (item: AccountItem) => {
    if (!window.confirm(`确认删除「${item.name}」？该账号下的知识库、会话和转本人记录都会一并删除。`)) return;
    try {
      await api.deleteAccount(item.id);
      toast("账号已删除", "ok");
      if (item.active) {
        window.location.reload();
        return;
      }
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    }
  };

  return (
    <div className="relative" ref={rootRef}>
      <button
        onClick={() => setOpen((value) => !value)}
        className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 transition hover:border-brand-300 hover:text-slate-900"
        title="切换微信账号（数据按账号隔离）"
      >
        <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-teal-600 text-[11px] font-semibold text-white">
          {(active?.name || "微").slice(0, 1)}
        </span>
        <span className="max-w-[120px] truncate font-medium">{active?.name || "选择微信账号"}</span>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="m6 9 6 6 6-6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {open ? (
        <div className="absolute right-0 top-11 z-40 w-72 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-lift animate-fade-up">
          <div className="border-b border-slate-100 px-3 py-2 text-[11px] text-slate-400">
            切换微信账号（知识库与会话互不污染）
          </div>
          <div className="max-h-64 overflow-y-auto p-1.5">
            {items.map((item) => (
              <div
                key={item.id}
                className={`group flex items-center gap-2 rounded-xl px-2.5 py-2 transition ${
                  item.active ? "bg-brand-50" : "hover:bg-slate-50"
                }`}
              >
                <button className="flex min-w-0 flex-1 items-center gap-2 text-left" onClick={() => activate(item.id)} disabled={busy}>
                  <span
                    className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[11px] font-semibold ${
                      item.active ? "bg-brand-500 text-white" : "bg-slate-100 text-slate-500"
                    }`}
                  >
                    {item.name.slice(0, 1)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1">
                      <span className="truncate text-xs font-medium text-slate-800">{item.name}</span>
                      {item.active ? <IconCheck size={12} className="text-brand-600" /> : null}
                    </span>
                    <span className="block truncate text-[10px] text-slate-400">
                      {item.wechat_id || "未填微信号"} · 文档 {item.documents} · 会话 {item.conversations}
                      {item.pending_escalations ? ` · 待处理 ${item.pending_escalations}` : ""}
                    </span>
                  </span>
                </button>
                {items.length > 1 ? (
                  <button
                    onClick={() => remove(item)}
                    className="rounded-lg p-1.5 text-slate-300 opacity-0 transition hover:bg-rose-50 hover:text-rose-500 group-hover:opacity-100"
                    title="删除账号"
                  >
                    <IconTrash size={13} />
                  </button>
                ) : null}
              </div>
            ))}
          </div>
          <button
            onClick={() => {
              setOpen(false);
              setDialog(true);
            }}
            className="flex w-full items-center gap-2 border-t border-slate-100 px-3 py-2.5 text-xs font-medium text-brand-600 hover:bg-brand-50"
          >
            <IconPlus size={14} /> 新建微信账号
          </button>
        </div>
      ) : null}

      {dialog
        ? createPortal(
            <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 px-4 backdrop-blur-sm">
              <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-lift animate-fade-up">
                <h3 className="text-base font-semibold text-slate-900">新建微信账号</h3>
                <p className="mt-1 text-xs text-slate-400">
                  每个账号拥有独立的知识库、会话与转本人记录；切换后 AI 只使用该账号的数据。
                </p>
                <div className="mt-4 space-y-3">
                  <div>
                    <label className="label">账号名称（必填）</label>
                    <input
                      className="input"
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                      placeholder="例如：工作微信 / 私人微信"
                    />
                  </div>
                  <div>
                    <label className="label">微信号（可选）</label>
                    <input
                      className="input"
                      value={wechatId}
                      onChange={(event) => setWechatId(event.target.value)}
                      placeholder="wxid_xxx 或手机号"
                    />
                  </div>
                  <div>
                    <label className="label">备注（可选）</label>
                    <input
                      className="input"
                      value={note}
                      onChange={(event) => setNote(event.target.value)}
                      placeholder="例如：对客户使用"
                    />
                  </div>
                </div>
                <div className="mt-5 flex justify-end gap-2">
                  <button className="btn-ghost" onClick={() => setDialog(false)} disabled={busy}>
                    取消
                  </button>
                  <button className="btn-primary" onClick={create} disabled={busy}>
                    创建并切换
                  </button>
                </div>
              </div>
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}
