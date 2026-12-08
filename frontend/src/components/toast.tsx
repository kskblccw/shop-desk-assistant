import React, { useEffect, useState } from "react";

type Toast = { id: number; text: string; tone: "ok" | "err" | "info" };

let listeners: ((items: Toast[]) => void)[] = [];
let items: Toast[] = [];
let seed = 1;

function emit() {
  listeners.forEach((listener) => listener([...items]));
}

export function toast(text: string, tone: Toast["tone"] = "info") {
  const item: Toast = { id: seed++, text, tone };
  items = [...items, item];
  emit();
  window.setTimeout(() => {
    items = items.filter((entry) => entry.id !== item.id);
    emit();
  }, 3200);
}

export function Toaster() {
  const [list, setList] = useState<Toast[]>([]);
  useEffect(() => {
    listeners.push(setList);
    return () => {
      listeners = listeners.filter((listener) => listener !== setList);
    };
  }, []);

  return (
    <div className="pointer-events-none fixed bottom-6 left-1/2 z-50 flex -translate-x-1/2 flex-col items-center gap-2">
      {list.map((item) => (
        <div
          key={item.id}
          className={`pointer-events-auto flex items-center gap-2 rounded-xl px-4 py-2.5 text-sm shadow-lift animate-fade-up ${
            item.tone === "ok"
              ? "bg-slate-900 text-white"
              : item.tone === "err"
              ? "bg-rose-600 text-white"
              : "bg-white text-slate-700 ring-1 ring-slate-200"
          }`}
        >
          {item.text}
        </div>
      ))}
    </div>
  );
}
