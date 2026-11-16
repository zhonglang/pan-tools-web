import { useEffect, useState } from "react";
import { api, type TiebaAuthor, type TiebaPost } from "../api";
import PageHeader from "../components/PageHeader";
import TableLoading from "../components/TableLoading";

function formatCount(value: number | null | undefined) {
  if (value == null) return "—";
  return value.toLocaleString("zh-CN");
}

function formatDelta(value: number | null | undefined) {
  if (value == null) return "—";
  if (value > 0) return `+${value.toLocaleString("zh-CN")}`;
  return value.toLocaleString("zh-CN");
}

export default function TiebaPage() {
  const [authors, setAuthors] = useState<TiebaAuthor[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [posts, setPosts] = useState<TiebaPost[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [postsLoaded, setPostsLoaded] = useState(false);
  const [busy, setBusy] = useState(false);

  const selected = authors.find((row) => row.id === selectedId) ?? null;

  async function loadAuthors(preferredId?: number | null) {
    const rows = await api.tiebaAuthors();
    setAuthors(rows);
    const nextId =
      preferredId != null && rows.some((row) => row.id === preferredId)
        ? preferredId
        : rows[0]?.id ?? null;
    setSelectedId(nextId);
    return nextId;
  }

  async function loadPosts(authorId: number | null) {
    if (authorId == null) {
      setPosts([]);
      setPostsLoaded(true);
      return;
    }
    setPostsLoaded(false);
    const rows = await api.tiebaPosts(authorId);
    setPosts(rows);
    setPostsLoaded(true);
  }

  useEffect(() => {
    let stopped = false;
    (async () => {
      try {
        const nextId = await loadAuthors();
        if (stopped) return;
        await loadPosts(nextId);
        if (!stopped) setError("");
      } catch (caught) {
        if (!stopped) setError(caught instanceof Error ? caught.message : "加载失败");
      } finally {
        if (!stopped) setLoaded(true);
      }
    })();
    return () => {
      stopped = true;
    };
  }, []);

  async function onSelect(authorId: number) {
    setSelectedId(authorId);
    setError("");
    try {
      await loadPosts(authorId);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "加载作品失败");
    }
  }

  async function onAdd() {
    const text = query.trim();
    if (!text || busy) return;
    setBusy(true);
    setError("");
    try {
      const created = await api.addTiebaAuthor(text);
      setQuery("");
      const nextId = await loadAuthors(created.id);
      await loadPosts(nextId);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "添加失败");
    } finally {
      setBusy(false);
    }
  }

  async function onDelete(author: TiebaAuthor) {
    if (!window.confirm(`确定删除监控作者「${author.name || author.tieba_uid}」？`)) return;
    setBusy(true);
    setError("");
    try {
      await api.deleteTiebaAuthor(author.id);
      const nextId = await loadAuthors(selectedId === author.id ? null : selectedId);
      await loadPosts(nextId);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "删除失败");
    } finally {
      setBusy(false);
    }
  }

  async function onRefresh() {
    if (selectedId == null || busy) return;
    setBusy(true);
    setError("");
    try {
      await api.refreshTiebaAuthor(selectedId);
      await loadAuthors(selectedId);
      await loadPosts(selectedId);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "刷新失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-5">
      <PageHeader title="贴吧监控" description="监控贴吧作者作品浏览量，凌晨自动落昨日数据" />
      {error ? <p className="rounded-xl bg-[#fef3f2] px-3 py-2 text-sm text-[#b42318]">{error}</p> : null}
      <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className="rounded-2xl border border-line bg-white">
          <div className="border-b border-line px-3 py-3">
            <p className="text-sm font-semibold text-ink">监控作者</p>
            <div className="mt-2 flex gap-2">
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void onAdd();
                }}
                placeholder="链接 / 用户名 / UID"
                className="h-9 min-w-0 flex-1 rounded-lg border border-line px-2.5 text-sm outline-none focus:border-primary"
              />
              <button
                type="button"
                disabled={busy || !query.trim()}
                onClick={() => void onAdd()}
                className="h-9 shrink-0 rounded-lg bg-primary px-3 text-sm font-semibold text-white disabled:opacity-50"
              >
                添加
              </button>
            </div>
          </div>
          <div className="max-h-[70vh] overflow-y-auto p-2">
            {!loaded ? (
              <p className="px-2 py-6 text-center text-sm text-ink/45">加载中…</p>
            ) : authors.length === 0 ? (
              <p className="px-2 py-6 text-center text-sm text-ink/45">暂无作者，先添加一个</p>
            ) : (
              <ul className="space-y-1">
                {authors.map((author) => {
                  const active = author.id === selectedId;
                  return (
                    <li key={author.id}>
                      <div
                        className={`flex items-center gap-1 rounded-xl px-2 py-2 ${
                          active ? "bg-muted" : "hover:bg-canvas"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => void onSelect(author.id)}
                          className="min-w-0 flex-1 text-left"
                        >
                          <p className="truncate text-sm font-semibold text-ink">{author.name || author.tieba_uid}</p>
                          <p className="truncate text-xs text-ink/45">UID {author.tieba_uid}</p>
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onDelete(author)}
                          className="rounded-lg px-2 py-1 text-xs text-ink/45 hover:bg-white hover:text-[#b42318]"
                        >
                          删除
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </aside>

        <section className="rounded-2xl border border-line bg-white">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
            <div>
              <p className="text-sm font-semibold text-ink">
                {selected ? selected.name || selected.tieba_uid : "作品列表"}
              </p>
              <p className="text-xs text-ink/45">
                {selected?.last_synced_at ? `最近刷新：${selected.last_synced_at}` : "尚未刷新"}
              </p>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={!selected || busy}
                onClick={() => void onRefresh()}
                className="h-9 rounded-lg border border-line px-3 text-sm font-semibold text-ink disabled:opacity-50"
              >
                刷新作品
              </button>
              <button
                type="button"
                disabled={!selected || busy}
                onClick={() => void onRefresh()}
                className="h-9 rounded-lg bg-primary px-3 text-sm font-semibold text-white disabled:opacity-50"
              >
                加载全部
              </button>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full text-left text-sm">
              <thead className="bg-canvas text-ink/50">
                <tr>
                  <th className="px-4 py-3 font-semibold">标题</th>
                  <th className="px-4 py-3 font-semibold">浏览量</th>
                  <th className="px-4 py-3 font-semibold">日增</th>
                </tr>
              </thead>
              <tbody>
                {!selected ? (
                  <tr>
                    <td colSpan={3} className="px-4 py-10 text-center text-ink/45">
                      选择左侧作者查看作品
                    </td>
                  </tr>
                ) : !postsLoaded ? (
                  <TableLoading colSpan={3} />
                ) : posts.length === 0 ? (
                  <tr>
                    <td colSpan={3} className="px-4 py-10 text-center text-ink/45">
                      暂无作品，点击「刷新作品」抓取
                    </td>
                  </tr>
                ) : (
                  posts.map((post) => (
                    <tr key={post.id} className="border-t border-line">
                      <td className="px-4 py-3">
                        <a
                          href={post.url}
                          target="_blank"
                          rel="noreferrer"
                          className="font-medium text-primary hover:underline"
                        >
                          {post.title || post.tid}
                        </a>
                      </td>
                      <td className="px-4 py-3 tabular-nums">{formatCount(post.view_count)}</td>
                      <td className="px-4 py-3 tabular-nums">{formatDelta(post.delta)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
