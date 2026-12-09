import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { toast } from "../components/toast";
import { Badge, Card, Empty, SectionTitle, Spinner } from "../components/ui";
import {
  IconBook,
  IconFolder,
  IconPlus,
  IconRefresh,
  IconSearch,
  IconSparkles,
  IconTrash,
  IconUpload,
  IconX,
} from "../components/icons";
import type { Document, DocumentDetail, IngestEvent, SearchHit } from "../types";
import { compactNumber, formatTime, sourceLabel } from "../utils";

const STATUS_TONE: Record<string, string> = {
  ok: "green",
  failed: "rose",
  duplicate: "amber",
  baseline: "slate",
};

export default function Knowledge() {
  const [documents, setDocuments] = useState<Document[]>([]);
  const [total, setTotal] = useState(0);
  const [keyword, setKeyword] = useState("");
  const [events, setEvents] = useState<IngestEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [noteOpen, setNoteOpen] = useState(false);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchHits, setSearchHits] = useState<SearchHit[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState("");
  const [editContent, setEditContent] = useState("");
  const [saving, setSaving] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const load = async (term = keyword) => {
    setLoading(true);
    try {
      const [docData, eventData] = await Promise.all([
        api.documents({ keyword: term, page_size: 100 }),
        api.ingestEvents(12),
      ]);
      setDocuments(docData.items);
      setTotal(docData.total);
      setEvents(eventData.items);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load("");
  }, []);

  const uploadFiles = async (files: File[]) => {
    if (files.length === 0) return;
    setUploading(true);
    try {
      const result = await api.upload(files);
      const ok = result.results.filter((item) => item.ok).length;
      const failed = result.results.length - ok;
      toast(`上传完成：成功 ${ok} 个${failed ? `，失败 ${failed} 个` : ""}`, failed ? "info" : "ok");
      result.results.filter((item) => !item.ok).forEach((item) => toast(`${item.file}：${item.message}`, "err"));
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setUploading(false);
    }
  };

  const openDetail = async (document: Document) => {
    setDetail(null);
    setEditing(false);
    setDetailLoading(true);
    try {
      const result = await api.documentDetail(document.id);
      setDetail(result.document);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setDetailLoading(false);
    }
  };

  const closeDetail = () => {
    setDetail(null);
    setEditing(false);
  };

  const startEdit = () => {
    if (!detail) return;
    setEditTitle(detail.title);
    setEditContent(detail.content);
    setEditing(true);
  };

  const saveEdit = async () => {
    if (!detail) return;
    if (!editTitle.trim() || !editContent.trim()) {
      toast("标题和内容都要填写", "err");
      return;
    }
    setSaving(true);
    try {
      const result = await api.updateDocument(detail.id, editTitle.trim(), editContent.trim());
      setDetail({ ...result.document, content: editContent.trim() });
      setEditing(false);
      toast(result.message || "已保存并重新索引", "ok");
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (document: Document) => {
    try {
      const result = await api.toggleDocument(document.id, !document.enabled);
      setDocuments((items) => items.map((item) => (item.id === document.id ? result.document : item)));
      toast(result.document.enabled ? "已启用" : "已停用（不再参与检索）", "ok");
    } catch (error) {
      toast((error as Error).message, "err");
    }
  };

  const remove = async (document: Document) => {
    if (!window.confirm(`确认删除《${document.title}》？切片会一并移除。`)) return;
    try {
      await api.deleteDocument(document.id);
      setDocuments((items) => items.filter((item) => item.id !== document.id));
      setTotal((value) => Math.max(0, value - 1));
      toast("已删除", "ok");
    } catch (error) {
      toast((error as Error).message, "err");
    }
  };

  const createNote = async () => {
    if (!noteTitle.trim() || !noteContent.trim()) {
      toast("标题和内容都要填写", "err");
      return;
    }
    try {
      const result = await api.createNote(noteTitle.trim(), noteContent.trim());
      toast(result.message || "已入库", "ok");
      setNoteOpen(false);
      setNoteTitle("");
      setNoteContent("");
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    }
  };

  const runSearch = async () => {
    if (!searchQuery.trim()) return;
    setSearching(true);
    try {
      const result = await api.search(searchQuery.trim(), 4);
      setSearchHits(result.results);
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setSearching(false);
    }
  };

  const rebuild = async () => {
    setRebuilding(true);
    try {
      const result = await api.reindex();
      toast(`重建完成：${result.documents} 篇 / ${result.chunks} 段`, "ok");
      await load();
    } catch (error) {
      toast((error as Error).message, "err");
    } finally {
      setRebuilding(false);
    }
  };

  const chunks = documents.reduce((sum, item) => sum + item.chunk_count, 0);
  const chars = documents.reduce((sum, item) => sum + item.char_count, 0);

  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-3">
        <Card className="card-pad">
          <p className="text-xs text-slate-500">知识文档</p>
          <p className="mt-1.5 text-2xl font-semibold text-slate-900">{total}</p>
          <p className="mt-1 text-[11px] text-slate-400">支持 txt / md / csv / docx / pdf</p>
        </Card>
        <Card className="card-pad">
          <p className="text-xs text-slate-500">检索切片</p>
          <p className="mt-1.5 text-2xl font-semibold text-slate-900">{chunks}</p>
          <p className="mt-1 text-[11px] text-slate-400">BM25 + 向量双路召回</p>
        </Card>
        <Card className="card-pad">
          <p className="text-xs text-slate-500">知识字数</p>
          <p className="mt-1.5 text-2xl font-semibold text-slate-900">{compactNumber(chars)}</p>
          <p className="mt-1 text-[11px] text-slate-400">手机 clawbot 发来的文件或文字会自动入库</p>
        </Card>
      </div>

      <div className="grid gap-5 xl:grid-cols-3">
        <div className="space-y-5 xl:col-span-2">
          <Card className="card-pad">
            <div
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                uploadFiles(Array.from(event.dataTransfer.files));
              }}
              className={`flex flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed px-6 py-8 text-center transition ${
                dragging ? "border-brand-400 bg-brand-50/60" : "border-slate-200 bg-slate-50/50"
              }`}
            >
              <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-white text-brand-600 shadow-soft">
                {uploading ? <Spinner /> : <IconUpload size={20} />}
              </span>
              <p className="text-sm font-medium text-slate-700">拖拽文件到这里，或点击选择</p>
              <p className="text-[11px] text-slate-400">
                txt / md / csv / docx / pdf，单个不超过 30MB，内容相同的文件自动去重
              </p>
              <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
                <button className="btn-primary" disabled={uploading} onClick={() => inputRef.current?.click()}>
                  <IconUpload size={16} /> 选择文件
                </button>
                <button className="btn-ghost" onClick={() => setNoteOpen(true)}>
                  <IconPlus size={16} /> 新建笔记
                </button>
                <button className="btn-ghost" disabled={rebuilding} onClick={rebuild}>
                  {rebuilding ? <Spinner /> : <IconRefresh size={16} />} 重建索引
                </button>
              </div>
              <input
                ref={inputRef}
                type="file"
                multiple
                accept=".txt,.md,.markdown,.csv,.docx,.pdf"
                className="hidden"
                onChange={(event) => {
                  uploadFiles(Array.from(event.target.files || []));
                  event.target.value = "";
                }}
              />
            </div>
          </Card>

          <Card>
            <div className="card-pad">
              <SectionTitle
                title="文档列表"
                desc="停用后不再参与 AI 检索，但保留内容"
                action={
                  <div className="flex items-center gap-2">
                    <div className="relative">
                      <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400">
                        <IconSearch size={15} />
                      </span>
                      <input
                        value={keyword}
                        onChange={(event) => setKeyword(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter") load(keyword);
                        }}
                        placeholder="搜索标题或内容"
                        className="input w-52 py-2 pl-9 text-xs"
                      />
                    </div>
                    <button className="btn-ghost px-3 py-2 text-xs" onClick={() => load(keyword)}>
                      查询
                    </button>
                  </div>
                }
              />
              {loading ? (
                <div className="flex items-center justify-center py-14 text-slate-400">
                  <Spinner />
                </div>
              ) : documents.length === 0 ? (
                <Empty
                  title="知识库还是空的"
                  hint="上传文档，或用手机上的 clawbot 把资料发给电脑端，助手会自动解析入库。"
                />
              ) : (
                <div className="overflow-x-auto rounded-xl border border-slate-100">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-slate-50/80 text-[11px] uppercase tracking-wide text-slate-400">
                      <tr>
                        <th className="px-3 py-2.5 font-medium">文档</th>
                        <th className="px-3 py-2.5 font-medium">来源</th>
                        <th className="px-3 py-2.5 font-medium">切片</th>
                        <th className="px-3 py-2.5 font-medium">入库时间</th>
                        <th className="px-3 py-2.5 font-medium">状态</th>
                        <th className="px-3 py-2.5 text-right font-medium">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {documents.map((document) => (
                        <tr key={document.id} className="transition hover:bg-slate-50/60">
                          <td className="max-w-[280px] px-3 py-3">
                            <button
                              className="block max-w-full truncate text-left font-medium text-slate-800 hover:text-brand-600 hover:underline"
                              onClick={() => openDetail(document)}
                              title="查看全文"
                            >
                              {document.title}
                            </button>
                            <p className="mt-0.5 truncate text-[11px] text-slate-400">
                              {document.preview || "（无预览）"}
                            </p>
                          </td>
                          <td className="px-3 py-3">
                            <Badge tone={document.source === "phone" ? "violet" : "slate"}>
                              {sourceLabel(document.source)}
                            </Badge>
                          </td>
                          <td className="px-3 py-3 text-xs text-slate-500">
                            {document.chunk_count} 段
                            <span className="ml-1 text-slate-300">/ {compactNumber(document.char_count)} 字</span>
                          </td>
                          <td className="px-3 py-3 text-xs text-slate-500">
                            {formatTime(document.created_at)}
                          </td>
                          <td className="px-3 py-3">
                            <button
                              onClick={() => toggle(document)}
                              className={`badge ${document.enabled ? "bg-brand-50 text-brand-700" : "bg-slate-100 text-slate-500"}`}
                            >
                              <span className={`h-1.5 w-1.5 rounded-full ${document.enabled ? "bg-brand-500" : "bg-slate-400"}`} />
                              {document.enabled ? "已启用" : "已停用"}
                            </button>
                          </td>
                          <td className="px-3 py-3 text-right">
                            <button
                              onClick={() => openDetail(document)}
                              className="rounded-lg px-2 py-1 text-xs text-slate-500 transition hover:bg-slate-100 hover:text-slate-700"
                              title="查看全文"
                            >
                              查看
                            </button>
                            <button
                              onClick={() => remove(document)}
                              className="rounded-lg p-1.5 text-slate-400 transition hover:bg-rose-50 hover:text-rose-500"
                              title="删除"
                            >
                              <IconTrash size={15} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </Card>
        </div>

        <div className="space-y-5">
          <Card className="card-pad">
            <SectionTitle title="召回测试" desc="用一句话验证 AI 会拿到哪些资料" />
            <div className="flex gap-2">
              <input
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") runSearch();
                }}
                placeholder="例如：口语课多少钱一课时"
                className="input"
              />
              <button className="btn-primary shrink-0" disabled={searching} onClick={runSearch}>
                {searching ? <Spinner /> : <IconSparkles size={16} />}
              </button>
            </div>
            <div className="mt-4 space-y-3">
              {searchHits === null ? (
                <p className="rounded-xl bg-slate-50 px-3 py-6 text-center text-xs text-slate-400">
                  输入问题后点击右上按钮，查看实际召回片段与融合得分。
                </p>
              ) : searchHits.length === 0 ? (
                <p className="rounded-xl bg-amber-50 px-3 py-6 text-center text-xs text-amber-600">
                  没有召回任何片段。AI 遇到具体事实类问题时会转本人，而不是编造答案。
                </p>
              ) : (
                searchHits.map((hit) => (
                  <div key={hit.chunk_id} className="rounded-xl border border-slate-100 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <p className="truncate text-xs font-medium text-slate-700">{hit.title}</p>
                      <span className="shrink-0 text-[10px] text-slate-400">
                        {hit.sources.join(" + ")} · {hit.score.toFixed(3)}
                        {hit.created_at ? ` · 入库 ${formatTime(hit.created_at)}` : ""}
                      </span>
                    </div>
                    <p className="mt-1.5 line-clamp-4 text-[11px] leading-relaxed text-slate-500">{hit.content}</p>
                  </div>
                ))
              )}
            </div>
          </Card>

          <Card className="card-pad">
            <SectionTitle title="入库日志" desc="手机来件与手动上传的记录" />
            {events.length === 0 ? (
              <Empty title="暂无入库记录" />
            ) : (
              <div className="space-y-2.5">
                {events.map((event) => (
                  <div key={event.id} className="flex items-start gap-2.5">
                    <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-400">
                      <IconFolder size={14} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <p className="truncate text-xs font-medium text-slate-700">{event.file_name}</p>
                        <Badge tone={STATUS_TONE[event.status] || "slate"}>{event.status}</Badge>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-slate-400">{event.message}</p>
                      <p className="text-[10px] text-slate-300">
                        {formatTime(event.created_at)} · {event.trigger}
                      </p>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>

      {noteOpen ? (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/30 px-4 backdrop-blur-sm">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-lift animate-fade-up">
            <div className="flex items-start justify-between">
              <div>
                <h3 className="text-base font-semibold text-slate-900">新建知识笔记</h3>
                <p className="mt-1 text-xs text-slate-400">直接写答案、政策、价目表等，保存后立即生效。</p>
              </div>
              <button className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100" onClick={() => setNoteOpen(false)}>
                <IconX size={16} />
              </button>
            </div>
            <div className="mt-5 space-y-4">
              <div>
                <label className="label">标题</label>
                <input
                  className="input"
                  value={noteTitle}
                  onChange={(event) => setNoteTitle(event.target.value)}
                  placeholder="例如：工作室课程价目表"
                />
              </div>
              <div>
                <label className="label">内容</label>
                <textarea
                  className="input min-h-[180px] resize-y leading-relaxed"
                  value={noteContent}
                  onChange={(event) => setNoteContent(event.target.value)}
                  placeholder="一对一口语课：每课时 320 元，10 课时起报…"
                />
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button className="btn-ghost" onClick={() => setNoteOpen(false)}>
                取消
              </button>
              <button className="btn-primary" onClick={createNote}>
                <IconBook size={16} /> 保存入库
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {detail || detailLoading ? (
        <div
          className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/30 px-4 backdrop-blur-sm"
          onClick={() => {
            if (!detailLoading && !saving) closeDetail();
          }}
        >
          <div
            className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl bg-white p-6 shadow-lift animate-fade-up"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0">
                <h3 className="truncate text-base font-semibold text-slate-900">
                  {detail?.title || "加载中…"}
                </h3>
                <p className="mt-1 text-xs text-slate-400">
                  {detail
                    ? `${sourceLabel(detail.source)} · ${detail.chunk_count} 段 / ${compactNumber(detail.char_count)} 字 · 入库 ${formatTime(detail.created_at)}`
                    : ""}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                {detail && !editing ? (
                  <button
                    className="rounded-lg px-2.5 py-1.5 text-xs text-slate-500 transition hover:bg-slate-100 hover:text-slate-700"
                    onClick={startEdit}
                  >
                    编辑
                  </button>
                ) : null}
                <button
                  className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100"
                  onClick={closeDetail}
                  title="关闭"
                >
                  <IconX size={16} />
                </button>
              </div>
            </div>
            {editing ? (
              <div className="mt-5 flex min-h-0 flex-1 flex-col gap-3">
                <div>
                  <label className="label">标题</label>
                  <input
                    className="input"
                    value={editTitle}
                    onChange={(event) => setEditTitle(event.target.value)}
                  />
                </div>
                <div className="flex min-h-0 flex-1 flex-col">
                  <label className="label">正文</label>
                  <textarea
                    className="input min-h-[300px] flex-1 resize-none leading-relaxed"
                    value={editContent}
                    onChange={(event) => setEditContent(event.target.value)}
                  />
                </div>
              </div>
            ) : (
              <div className="mt-5 flex-1 overflow-y-auto rounded-xl border border-slate-100 bg-slate-50/60 p-4">
                {detailLoading ? (
                  <div className="flex items-center justify-center py-10 text-slate-400">
                    <Spinner />
                  </div>
                ) : (
                  <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-700">
                    {detail?.content}
                  </p>
                )}
              </div>
            )}
            {editing ? (
              <div className="mt-4 flex shrink-0 items-center justify-between gap-3">
                <p className="text-[11px] text-slate-400">保存后会重新切片并向量化，立即参与检索</p>
                <div className="flex gap-2">
                  <button className="btn-ghost" disabled={saving} onClick={() => setEditing(false)}>
                    取消
                  </button>
                  <button className="btn-primary" disabled={saving} onClick={saveEdit}>
                    {saving ? <Spinner /> : null} 保存
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
