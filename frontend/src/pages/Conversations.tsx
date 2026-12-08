import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../api";
import { toast } from "../components/toast";
import { Badge, Card, Empty, SectionTitle, Spinner } from "../components/ui";
import { IconChat, IconSend, IconUser } from "../components/icons";
import type { Conversation, ConversationMemory, Message } from "../types";
import { formatTime } from "../utils";

export default function Conversations() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [selected, setSelected] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [memory, setMemory] = useState<ConversationMemory | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const listRef = useRef<HTMLDivElement | null>(null);

  const loadList = async () => {
    try {
      const data = await api.conversations();
      setConversations(data.items);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setLoading(false);
    }
  };

  const openDetail = async (conversation: Conversation) => {
    setSelected(conversation);
    setMemory(null);
    setDetailLoading(true);
    try {
      const data = await api.messages(conversation.id);
      setMessages(data.messages);
      setMemory(data.memory);
      setSelected(data.conversation);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setDetailLoading(false);
    }
  };

  useEffect(() => {
    loadList();
  }, []);

  // 打开会话、消息更新后直接定位到最新一条（不用平滑滚动，切换会话时不会从头滑到尾）
  useLayoutEffect(() => {
    const el = listRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages, selected?.id, detailLoading]);

  const toggleAuto = async (conversation: Conversation) => {
    try {
      const result = await api.setAutoReply(conversation.id, !conversation.auto_reply);
      toast(result.auto_reply ? "已恢复自动回复" : "已暂停自动回复", "ok");
      await loadList();
      setSelected((current) =>
        current && current.id === result.id ? { ...current, auto_reply: result.auto_reply } : current
      );
    } catch (error) {
      toast((error as Error).message, "err");
    }
  };

  return (
    <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
      <Card className="h-fit lg:sticky lg:top-[86px]">
        <div className="card-pad">
          <SectionTitle title="好友会话" desc={`${conversations.length} 个联系人`} />
          {loading ? (
            <div className="flex justify-center py-12 text-slate-400">
              <Spinner />
            </div>
          ) : conversations.length === 0 ? (
            <Empty title="暂无会话" hint="worker 上线收到消息后，会自动为每个好友建立会话。" />
          ) : (
            <div className="max-h-[62vh] space-y-1 overflow-y-auto pr-1">
              {conversations.map((conversation) => {
                return (
                  <button
                    key={conversation.id}
                    onClick={() => openDetail(conversation)}
                    className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition ${
                      selected?.id === conversation.id ? "bg-brand-50" : "hover:bg-slate-50"
                    }`}
                  >
                    <span
                      className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-sm font-medium ${
                        selected?.id === conversation.id ? "bg-brand-100 text-brand-700" : "bg-slate-100 text-slate-500"
                      }`}
                    >
                      {conversation.contact.slice(0, 1)}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium text-slate-800">
                        {conversation.contact}
                      </span>
                      <span className="block text-[11px] text-slate-400">
                        {conversation.message_count} 条 · {formatTime(conversation.last_message_at)}
                      </span>
                    </span>
                    {!conversation.auto_reply ? (
                      <span className="badge shrink-0 bg-slate-100 text-slate-500">已暂停</span>
                    ) : null}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </Card>

      <Card className="h-fit">
        {!selected ? (
          <div className="flex flex-col items-center justify-center gap-3 py-24 text-center">
            <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
              <IconChat size={26} />
            </span>
            <p className="text-sm font-medium text-slate-600">选择一个好友查看对话</p>
            <p className="text-xs text-slate-400">AI 的回复与「转本人」原因都会记录在这里。</p>
          </div>
        ) : (
          <div className="flex h-full flex-col">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
              <div className="flex items-center gap-3">
                <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-700">
                  <IconUser size={20} />
                </span>
                <div>
                  <p className="text-sm font-semibold text-slate-900">{selected.contact}</p>
                  <p className="text-xs text-slate-400">
                    {selected.auto_reply ? "自动回复已开启" : "自动回复已暂停（也可在转本人页移出黑名单）"}
                  </p>
                </div>
              </div>
              <button
                className={selected.auto_reply ? "btn-danger" : "btn-primary"}
                onClick={() => toggleAuto(selected)}
              >
                {selected.auto_reply ? "暂停自动回复" : "恢复自动回复"}
              </button>
            </div>

            {memory?.summary ? (
              <div className="border-b border-slate-100 bg-slate-50/60 px-5 py-3">
                <p className="text-[11px] font-medium text-slate-500">
                  长期记忆 · 更新于 {formatTime(memory.updated_at)} · 已压缩 {memory.compressed_count} 条
                </p>
                <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-slate-600">
                  {memory.summary}
                </p>
              </div>
            ) : null}

            <div ref={listRef} className="h-[56vh] overflow-y-auto px-5 py-5">
              {detailLoading ? (
                <div className="flex justify-center py-16 text-slate-400">
                  <Spinner />
                </div>
              ) : (
                <div className="space-y-4">
                  {messages.map((message) => {
                    const isUser = message.role === "user";
                    return (
                      <div key={message.id} className={`flex ${isUser ? "justify-start" : "justify-end"}`}>
                        <div
                          className={`max-w-[78%] rounded-2xl px-4 py-2.5 ${
                            isUser
                              ? "rounded-tl-sm bg-slate-100 text-slate-700"
                              : message.decision === "escalate"
                              ? "rounded-tr-sm bg-amber-50 text-amber-700 ring-1 ring-amber-100"
                              : "rounded-tr-sm bg-brand-500 text-white"
                          }`}
                        >
                          {isUser ? (
                            <p className="text-sm leading-relaxed">{message.content || "[图片消息]"}</p>
                          ) : message.decision === "escalate" ? (
                            <div>
                              <p className="text-xs font-semibold">未自动回复 · 已转本人</p>
                              <p className="mt-1 text-xs leading-relaxed">{message.content}</p>
                            </div>
                          ) : (
                            <p className="text-sm leading-relaxed">{message.content}</p>
                          )}
                          <p
                            className={`mt-1.5 text-[10px] ${
                              isUser ? "text-slate-400" : message.decision === "escalate" ? "text-amber-500" : "text-white/70"
                            }`}
                          >
                            {formatTime(message.created_at)}
                            {message.image_count > 0 ? ` · ${message.image_count} 张图片` : ""}
                          </p>
                        </div>
                      </div>
                    );
                  })}
                  {messages.length === 0 ? (
                    <Empty title="没有消息记录" hint="该好友的消息往来会从下一条开始记录。" />
                  ) : null}
                </div>
              )}
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
