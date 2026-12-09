import { useState } from "react";
import { api, setToken } from "../api";

export default function Unlock({ onUnlock }: { onUnlock: () => void }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async () => {
    const token = value.trim();
    if (!token) {
      setError("请输入访问口令");
      return;
    }
    setBusy(true);
    setError("");
    setToken(token);
    try {
      await api.status();
      onUnlock();
    } catch (err) {
      setToken("");
      setError((err as Error).message || "口令不正确");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
      <div className="w-full max-w-sm rounded-2xl bg-white p-7 shadow-lift">
        <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-brand-50 text-brand-600">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
            <rect x="4" y="10" width="16" height="10" rx="2.5" />
            <path d="M8 10V7a4 4 0 0 1 8 0v3" strokeLinecap="round" />
          </svg>
        </div>
        <h1 className="mt-4 text-lg font-semibold tracking-tight text-slate-900">微信助手控制台</h1>
        <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
          这个控制台只允许本机带口令访问。口令在项目目录的
          <code className="mx-1 rounded bg-slate-100 px-1 py-0.5 text-[11px] text-slate-600">
            data/access_token.txt
          </code>
          ，也可以在 .env 里用 ACCESS_TOKEN 指定。
        </p>
        <input
          className="input mt-5"
          type="password"
          autoFocus
          value={value}
          placeholder="粘贴访问口令"
          onChange={(event) => setValue(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") submit();
          }}
        />
        {error ? <p className="mt-2 text-xs text-rose-500">{error}</p> : null}
        <button className="btn-primary mt-4 w-full justify-center" disabled={busy} onClick={submit}>
          {busy ? "验证中…" : "进入控制台"}
        </button>
      </div>
    </div>
  );
}
