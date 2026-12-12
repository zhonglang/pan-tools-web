import { useEffect, useMemo, useState } from "react";
import { api, type TiebaAuthor, type TiebaPost } from "../api";
import PageHeader from "../components/PageHeader";
import TableLoading from "../components/TableLoading";
import TablePager, { PAGE_SIZE, pageOf } from "../components/TablePager";

type SortKey = "view_count" | "delta" | "reply_count" | "published_at";
type SortDir = "asc" | "desc";
type TableSort = { key: SortKey; dir: SortDir };

function formatCount(value: number | null | undefined) {
  if (value == null) return "—";
  return value.toLocaleString("zh-CN");
}

function formatDelta(value: number | null | undefined) {
  if (value == null) return "—";
  if (value > 0) return `+${value.toLocaleString("zh-CN")}`;
  return value.toLocaleString("zh-CN");
}

function formatTime(value: string | null | undefined) {
  if (!value) return "—";
  const normalized = /(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? value : `${value}Z`;
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(normalized));
}

function comparePosts(left: TiebaPost, right: TiebaPost, sort: TableSort) {
  const factor = sort.dir === "asc" ? 1 : -1;
  if (sort.key === "published_at") {
    const leftTs = left.published_at ? Date.parse(left.published_at) : 0;
    const rightTs = right.published_at ? Date.parse(right.published_at) : 0;
    return (leftTs - rightTs) * factor || right.id - left.id;
  }
  const leftValue = left[sort.key] ?? Number.NEGATIVE_INFINITY;
  const rightValue = right[sort.key] ?? Number.NEGATIVE_INFINITY;
  return (leftValue - rightValue) * factor || right.id - left.id;
}

function SortHeader({
  label,
  sortKey,
  tableSort,
  onSort,
}: {
  label: string;
  sortKey: SortKey;
  tableSort: TableSort;
  onSort: (key: SortKey) => void;
}) {
  const active = tableSort.key === sortKey;
  return (
    <th
      className="whitespace-nowrap px-4 py-3 font-semibold"
      aria-sort={active ? (tableSort.dir === "asc" ? "ascending" : "descending") : "none"}
    >
      <button
        type="button"
        onClick={() => onSort(sortKey)}
        className={`inline-flex items-center gap-1 ${active ? "text-ink" : "text-ink/50 hover:text-ink/70"}`}
      >
        {label}
        <span className="w-3 text-[10px]" aria-hidden="true">
          {active ? (tableSort.dir === "asc" ? "↑" : "↓") : "↕"}
        </span>
      </button>
    </th>
  );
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
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const [tableSort, setTableSort] = useState<TableSort>({ key: "view_count", dir: "desc" });
  const [forumFilter, setForumFilter] = useState<string | null>(null);
  const [titleSearch, setTitleSearch] = useState("");

  const selected = authors.find((row) => row.id === selectedId) ?? null;

  const forumStats = useMemo(() => {
    const map = new Map<string, { name: string; count: number; views: number }>();
    for (const post of posts) {
      const name = post.forum_name?.trim() || "未知贴吧";
      const current = map.get(name) ?? { name, count: 0, views: 0 };
      current.count += 1;
      current.views += post.view_count || 0;
      map.set(name, current);
    }
    return [...map.values()].sort((a, b) => b.count - a.count || b.views - a.views);
  }, [posts]);

  const filteredPosts = useMemo(() => {
    const keyword = titleSearch.trim().toLowerCase();
    let rows = posts;
    if (forumFilter != null) {
      rows = rows.filter((post) => (post.forum_name?.trim() || "未知贴吧") === forumFilter);
    }
    if (keyword) {
      rows = rows.filter((post) => (post.title || "").toLowerCase().includes(keyword));
    }
    return [...rows].sort((left, right) => comparePosts(left, right, tableSort));
  }, [posts, forumFilter, tableSort, titleSearch]);

  const paged = useMemo(
    () => pageOf(filteredPosts, page, pageSize),
    [filteredPosts, page, pageSize],
  );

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
      setPage(1);
      setForumFilter(null);
      setTitleSearch("");
      return;
    }
    setPostsLoaded(false);
    const rows = await api.tiebaPosts(authorId);
    setPosts(rows);
    setPage(1);
    setForumFilter(null);
    setTitleSearch("");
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

  function onSort(key: SortKey) {
    setTableSort((current) =>
      current.key === key
        ? { key, dir: current.dir === "asc" ? "desc" : "asc" }
        : { key, dir: key === "published_at" ? "desc" : "desc" },
    );
    setPage(1);
  }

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

  async function onPin(author: TiebaAuthor) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await api.pinTiebaAuthor(author.id, !author.pinned);
      await loadAuthors(selectedId);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "置顶失败");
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
      <PageHeader title="数据监控" description="监控贴吧作者作品浏览量，凌晨自动落昨日数据" />
      {error ? <p className="rounded-xl bg-[#fef3f2] px-3 py-2 text-sm text-[#b42318]">{error}</p> : null}
      <div className="grid gap-4 xl:grid-cols-[260px_minmax(0,1fr)]">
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
                placeholder="主页链接（推荐）/ 用户名 / 数字UID"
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
                        className={`flex items-start gap-1 rounded-xl px-2 py-2 ${
                          active ? "bg-muted" : "hover:bg-canvas"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => void onSelect(author.id)}
                          className="min-w-0 flex-1 text-left"
                        >
                          <p className="truncate text-sm font-semibold text-ink">
                            {author.pinned ? (
                              <span className="mr-1 text-amber-500" title="已置顶">
                                ★
                              </span>
                            ) : null}
                            {author.name || author.tieba_uid}
                          </p>
                          <p className="truncate text-xs text-ink/45">{author.post_count} 帖</p>
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void onPin(author)}
                          className={`rounded-lg px-2 py-1 text-xs hover:bg-white ${
                            author.pinned ? "text-amber-600" : "text-ink/45 hover:text-ink/70"
                          }`}
                          title={author.pinned ? "取消置顶" : "置顶"}
                        >
                          {author.pinned ? "取消置顶" : "置顶"}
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

        <section className="min-w-0 rounded-2xl border border-line bg-white">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
            <div>
              <p className="text-sm font-semibold text-ink">
                {selected ? selected.name || selected.tieba_uid : "作品列表"}
              </p>
              <p className="text-xs text-ink/45">
                {selected?.last_synced_at ? `最近刷新：${selected.last_synced_at}` : "尚未刷新"}
                {postsLoaded ? ` · 共 ${posts.length} 条` : ""}
                {forumFilter || titleSearch.trim()
                  ? ` · 当前显示 ${filteredPosts.length} 条`
                  : ""}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={titleSearch}
                onChange={(event) => {
                  setTitleSearch(event.target.value);
                  setPage(1);
                }}
                disabled={!selected}
                placeholder="搜索标题"
                className="h-9 w-44 rounded-lg border border-line px-2.5 text-sm outline-none focus:border-primary disabled:opacity-50 sm:w-56"
              />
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

          {selected && postsLoaded && forumStats.length > 0 ? (
            <div className="border-b border-line px-4 py-3">
              <div className="mb-2 flex items-center justify-between gap-2">
                <p className="text-xs font-semibold text-ink/55">所在贴吧统计</p>
                {forumFilter ? (
                  <button
                    type="button"
                    onClick={() => {
                      setForumFilter(null);
                      setPage(1);
                    }}
                    className="text-xs text-primary hover:underline"
                  >
                    清除筛选
                  </button>
                ) : null}
              </div>
              <div className="flex flex-wrap gap-2">
                {forumStats.map((item) => {
                  const active = forumFilter === item.name;
                  return (
                    <button
                      key={item.name}
                      type="button"
                      onClick={() => {
                        setForumFilter((current) => (current === item.name ? null : item.name));
                        setPage(1);
                      }}
                      className={`rounded-lg border px-2.5 py-1.5 text-left text-xs transition ${
                        active
                          ? "border-primary bg-primary/5 text-primary"
                          : "border-line bg-canvas text-ink/75 hover:border-ink/25"
                      }`}
                    >
                      <span className="font-semibold">{item.name}</span>
                      <span className="ml-1.5 text-ink/45">
                        {item.count} 帖 · 浏览 {formatCount(item.views)}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          ) : null}

          {/* Mobile cards */}
          <div className="divide-y divide-line md:hidden">
            {!selected ? (
              <p className="px-4 py-10 text-center text-sm text-ink/45">选择上方作者查看作品</p>
            ) : !postsLoaded ? (
              <p className="px-4 py-10 text-center text-sm text-ink/45">正在加载…</p>
            ) : filteredPosts.length === 0 ? (
              <p className="px-4 py-10 text-center text-sm text-ink/45">
                {posts.length === 0
                  ? "暂无作品，点击「刷新作品」抓取"
                  : "没有匹配的作品，试试改搜索词或清除贴吧筛选"}
              </p>
            ) : (
              paged.rows.map((post) => (
                <div key={post.id} className="space-y-2.5 p-4">
                  <a
                    href={post.url}
                    target="_blank"
                    rel="noreferrer"
                    className="block text-sm font-semibold leading-5 text-primary hover:underline"
                  >
                    {post.title || post.tid}
                  </a>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink/60">
                    <span className="rounded-md bg-muted px-2 py-0.5 font-medium text-ink/80">
                      {post.forum_name || "未知贴吧"}
                    </span>
                    <span className="tabular-nums">{formatTime(post.published_at)}</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 rounded-xl bg-canvas px-3 py-2 text-center">
                    <div>
                      <p className="text-[11px] text-ink/45">浏览量</p>
                      <p className="mt-0.5 text-xs font-bold text-ink tabular-nums">{formatCount(post.view_count)}</p>
                    </div>
                    <div>
                      <p className="text-[11px] text-ink/45">日增</p>
                      <p className="mt-0.5 text-xs font-bold text-ink tabular-nums">{formatDelta(post.delta)}</p>
                    </div>
                    <div>
                      <p className="text-[11px] text-ink/45">回复</p>
                      <p className="mt-0.5 text-xs font-bold text-ink tabular-nums">{formatCount(post.reply_count)}</p>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>

          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[960px] text-left text-sm">
              <thead className="bg-canvas text-ink/50">
                <tr>
                  <th className="px-4 py-3 font-semibold">标题</th>
                  <th className="whitespace-nowrap px-4 py-3 font-semibold">所在贴吧</th>
                  <SortHeader label="浏览量" sortKey="view_count" tableSort={tableSort} onSort={onSort} />
                  <SortHeader label="日增" sortKey="delta" tableSort={tableSort} onSort={onSort} />
                  <SortHeader label="回复" sortKey="reply_count" tableSort={tableSort} onSort={onSort} />
                  <SortHeader label="发布时间" sortKey="published_at" tableSort={tableSort} onSort={onSort} />
                </tr>
              </thead>
              <tbody>
                {!selected ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-10 text-center text-ink/45">
                      选择左侧作者查看作品
                    </td>
                  </tr>
                ) : !postsLoaded ? (
                  <TableLoading colSpan={6} />
                ) : filteredPosts.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-10 text-center text-ink/45">
                      {posts.length === 0
                        ? "暂无作品，点击「刷新作品」抓取"
                        : "没有匹配的作品，试试改搜索词或清除贴吧筛选"}
                    </td>
                  </tr>
                ) : (
                  paged.rows.map((post) => (
                    <tr key={post.id} className="border-t border-line">
                      <td className="max-w-[420px] px-4 py-3">
                        <a
                          href={post.url}
                          target="_blank"
                          rel="noreferrer"
                          className="font-medium text-primary hover:underline"
                        >
                          {post.title || post.tid}
                        </a>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3 text-ink/80">{post.forum_name || "—"}</td>
                      <td className="whitespace-nowrap px-4 py-3 tabular-nums">{formatCount(post.view_count)}</td>
                      <td className="whitespace-nowrap px-4 py-3 tabular-nums">{formatDelta(post.delta)}</td>
                      <td className="whitespace-nowrap px-4 py-3 tabular-nums">{formatCount(post.reply_count)}</td>
                      <td className="whitespace-nowrap px-4 py-3 text-ink/70">{formatTime(post.published_at)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
          {selected && postsLoaded && filteredPosts.length > 0 ? (
            <div className="border-t border-line px-4 py-3">
              <TablePager
                page={paged.page}
                total={paged.total}
                pageSize={pageSize}
                onPage={setPage}
                onPageSize={(size) => {
                  setPageSize(size);
                  setPage(1);
                }}
              />
            </div>
          ) : null}
        </section>
      </div>
    </div>
  );
}
