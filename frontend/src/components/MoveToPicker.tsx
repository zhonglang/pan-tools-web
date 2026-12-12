import { useEffect, useMemo, useState } from "react";
import { api, type CopyTargetResult, type DirEntry } from "../api";
import type { FolderCrumb } from "./FolderPicker";
import SearchInput from "./SearchInput";

function normalizePath(path: string) {
  const cleaned = path.trim().replace(/\/+$/, "");
  return cleaned || "/";
}

function parentOf(directory: string) {
  const normalized = normalizePath(directory);
  if (normalized === "/") return null;
  const parent = normalized.slice(0, normalized.lastIndexOf("/"));
  return parent || "/";
}

function crumbs(directory: string): FolderCrumb[] {
  const items = [{ name: "根目录", path: "/" }];
  const normalized = normalizePath(directory);
  if (normalized === "/") return items;
  let current = "";
  for (const part of normalized.split("/").filter(Boolean)) {
    current += `/${part}`;
    items.push({ name: part, path: current });
  }
  return items;
}

function isSelfOrDescendant(source: string, target: string) {
  const src = normalizePath(source);
  const tgt = normalizePath(target);
  if (src === "/") return false;
  return tgt === src || tgt.startsWith(`${src}/`);
}

function FolderIcon() {
  return (
    <svg viewBox="0 0 24 24" className="h-5 w-5 shrink-0 text-[#f97316]" aria-hidden="true">
      <path
        fill="currentColor"
        d="M3.2 6.8A2.2 2.2 0 0 1 5.4 4.6h4.1c.5 0 1 .2 1.4.6l1.2 1.3h6.5a2.2 2.2 0 0 1 2.2 2.2v8.5a2.2 2.2 0 0 1-2.2 2.2H5.4a2.2 2.2 0 0 1-2.2-2.2V6.8Z"
      />
    </svg>
  );
}

export default function MoveToPicker({
  accountId,
  mode = "move",
  sourcePaths,
  sourceLabel,
  sourceDir,
  initialTrail,
  pending = false,
  error = "",
  failures = [],
  onCancel,
  onConfirm,
  onCreated,
}: {
  accountId: number;
  mode?: "move" | "copy";
  sourcePaths: string[];
  sourceLabel: string;
  sourceDir: string;
  initialTrail?: FolderCrumb[];
  pending?: boolean;
  error?: string;
  failures?: CopyTargetResult[];
  onCancel: () => void;
  onConfirm: (dest: string) => void;
  onCreated: () => void;
}) {
  const isCopy = mode === "copy";
  const named = Boolean(initialTrail?.length);
  const normalizedSourceDir = normalizePath(sourceDir);
  const startTrail = named ? initialTrail! : [{ name: "根目录", path: "/" }];
  const startPath = named ? startTrail[startTrail.length - 1].path : normalizedSourceDir;

  const [view, setView] = useState(startPath);
  const [selected, setSelected] = useState(startPath);
  const [trail, setTrail] = useState<FolderCrumb[]>(startTrail);
  const [entries, setEntries] = useState<DirEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [query, setQuery] = useState("");

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .files(accountId, view)
      .then((rows) => {
        if (cancelled) return;
        setEntries(rows);
        setLoadError("");
      })
      .catch((caught: Error) => {
        if (cancelled) return;
        if (view !== "/") {
          setView("/");
          setSelected("/");
          if (named) setTrail([{ name: "根目录", path: "/" }]);
        }
        setLoadError(caught.message);
        setEntries([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [accountId, view, reloadKey, named]);

  const folders = useMemo(
    () => entries.filter((entry) => entry.is_dir).slice().sort((left, right) => left.name.localeCompare(right.name, "zh-CN")),
    [entries],
  );
  const trimmedQuery = query.trim();
  const visibleFolders = useMemo(() => {
    const needle = trimmedQuery.toLowerCase();
    if (!needle) return folders;
    return folders.filter((folder) => folder.name.toLowerCase().includes(needle));
  }, [folders, trimmedQuery]);
  const parent = parentOf(view);

  function isBlocked(targetPath: string) {
    return sourcePaths.some((src) => isSelfOrDescendant(src, targetPath));
  }

  function open(path: string, folderName?: string) {
    if (pending || isBlocked(path)) return;
    setView(path);
    setSelected(path);
    setQuery("");
    if (named) {
      setTrail((current) => {
        const index = current.findIndex((item) => item.path === path);
        if (index >= 0) return current.slice(0, index + 1);
        return [...current, { name: folderName || "文件夹", path }];
      });
    }
    setNaming(false);
    setName("");
    setLoadError("");
  }

  function selectionTrail() {
    if (!named) return crumbs(selected);
    const index = trail.findIndex((item) => item.path === selected);
    if (index >= 0) return trail.slice(0, index + 1);
    const folder = folders.find((item) => item.path === selected);
    if (folder) return [...trail, { name: folder.name, path: folder.path }];
    return trail;
  }

  const selectedNormalized = normalizePath(selected);
  const sameAsSource = selectedNormalized === normalizedSourceDir;
  const blockedSelected = isBlocked(selectedNormalized);
  const selectedLabel = named ? selectionTrail().map((item) => item.name).join(" / ") : selectedNormalized;
  const visibleTrail = named ? trail : crumbs(view);
  const canGoBack = named ? trail.length > 1 : parent !== null;

  async function createFolder() {
    const folderName = name.trim();
    if (!folderName) {
      setLoadError("请输入文件夹名称");
      return;
    }
    setCreating(true);
    setLoadError("");
    try {
      const created = await api.createFolder(accountId, view, folderName);
      setName("");
      setNaming(false);
      setSelected(created.path);
      setReloadKey((value) => value + 1);
      onCreated();
    } catch (caught) {
      setLoadError(caught instanceof Error ? caught.message : "新建文件夹失败");
    } finally {
      setCreating(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-30 flex items-center justify-center bg-[#101828]/40 px-4 py-6"
      onClick={() => {
        if (!pending) onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="move-to-title"
        className="flex max-h-[calc(100vh-3rem)] w-full max-w-lg min-h-0 flex-col overflow-hidden rounded-2xl border border-line bg-white"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="shrink-0 px-6 pt-6">
          <div className="flex items-center justify-between">
            <h2 id="move-to-title" className="text-xl font-semibold text-[#1f2430]">
              {isCopy ? "复制到" : "移动到"}
            </h2>
            <button
              type="button"
              aria-label="关闭"
              disabled={pending}
              onClick={onCancel}
              className="grid h-8 w-8 place-items-center text-xl text-[#98a2b3] disabled:opacity-40"
            >
              ×
            </button>
          </div>
          <p className="mt-2 text-sm text-[#667085]">
            将{sourceLabel}
            {isCopy ? "复制到目标目录（同名自动编号）。" : "移动到目标目录。"}
            单击选中文件夹，双击或点「进入」浏览子目录。
          </p>

          <div className="mt-4 flex items-center gap-3 border-b border-[#eef0f4] pb-3 text-sm">
            <button
              type="button"
              disabled={pending || !canGoBack}
              onClick={() => {
                if (named) {
                  const previous = trail[trail.length - 2];
                  if (previous) open(previous.path);
                  return;
                }
                if (parent) open(parent);
              }}
              className="text-[#98a2b3] disabled:opacity-35"
            >
              〈 返回
            </button>
            <nav className="flex min-w-0 flex-wrap items-center gap-1 font-medium text-[#1f2430]">
              {visibleTrail.map((crumb, index) => (
                <span key={crumb.path} className="flex items-center gap-1">
                  {index > 0 ? <span className="text-[#d0d5dd]">/</span> : null}
                  <button type="button" disabled={pending} onClick={() => open(crumb.path)}>
                    {crumb.name}
                  </button>
                </span>
              ))}
            </nav>
          </div>

          <div className="mt-3 flex items-center gap-2">
            <SearchInput
              value={query}
              disabled={pending}
              onChange={setQuery}
              onClear={() => setQuery("")}
              placeholder="搜索当前目录下的文件夹"
              ariaLabel="搜索目标文件夹"
              className="flex-1"
            />
            {trimmedQuery && !loading ? (
              <span className="shrink-0 text-xs text-[#98a2b3]">
                {visibleFolders.length}/{folders.length}
              </span>
            ) : null}
          </div>
        </div>

        <div className="mt-2 min-h-0 flex-1 overflow-y-auto px-6">
          {loading ? <p className="px-2 py-8 text-sm text-[#98a2b3]">正在读取目录</p> : null}
          {!loading && folders.length === 0 ? <p className="px-2 py-8 text-sm text-[#98a2b3]">这个目录下没有子文件夹</p> : null}
          {!loading && folders.length > 0 && visibleFolders.length === 0 ? (
            <p className="px-2 py-8 text-sm text-[#98a2b3]">没有匹配「{trimmedQuery}」的文件夹</p>
          ) : null}
          {!loading
            ? visibleFolders.map((folder) => {
                const blocked = isBlocked(folder.path);
                const active = selected === folder.path;
                return (
                  <div
                    key={folder.path}
                    onDoubleClick={() => {
                      if (!blocked) open(folder.path, folder.name);
                    }}
                    className={`flex items-center rounded-xl px-3 py-3 ${active ? "bg-muted" : "hover:bg-[#fafafa]"}`}
                  >
                    <button
                      type="button"
                      disabled={pending || blocked}
                      onClick={() => setSelected(folder.path)}
                      className="flex min-w-0 flex-1 items-center gap-2 text-left disabled:opacity-45"
                    >
                      <FolderIcon />
                      <span className="truncate text-sm font-medium text-[#1f2430]">{folder.name}</span>
                      {blocked ? <span className="shrink-0 text-xs text-[#98a2b3]">不可选</span> : null}
                    </button>
                    <button
                      type="button"
                      disabled={pending || blocked}
                      onClick={() => open(folder.path, folder.name)}
                      className="shrink-0 px-2 text-sm text-[#667085] disabled:opacity-35"
                    >
                      进入
                    </button>
                  </div>
                );
              })
            : null}
        </div>

        <div className="shrink-0 px-6 pb-6 pt-3">
          {loadError ? <p className="mb-2 text-sm text-danger">{loadError}</p> : null}
          {error ? <p className="mb-2 text-sm text-danger">{error}</p> : null}
          {failures.length > 0 ? (
            <ul className="mb-2 max-h-24 overflow-y-auto rounded-xl bg-[#fef3f2] px-3 py-2 text-sm text-[#b42318]">
              {failures.map((row) => (
                <li key={row.path}>
                  {row.name || row.path}：{row.error || "复制失败"}
                </li>
              ))}
            </ul>
          ) : null}

          <div className="rounded-xl bg-[#f7f8fa] px-4 py-3 text-sm text-[#98a2b3]">
            目标目录：<span className="text-[#344054]">{selectedLabel}</span>
            {sameAsSource && !isCopy ? <span className="ml-2 text-xs text-[#98a2b3]">（当前所在目录）</span> : null}
          </div>

          {naming ? (
            <form
              className="mt-3 flex gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                void createFolder();
              }}
            >
              <input
                autoFocus
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="请输入文件夹名称"
                aria-label="文件夹名称"
                className="h-10 min-w-0 flex-1 rounded-xl border border-[#e4e7ee] px-3 text-sm outline-none"
              />
              <button type="submit" disabled={creating || pending} className="h-10 rounded-xl bg-ink px-4 text-sm font-medium text-white disabled:opacity-50">
                {creating ? "正在创建" : "创建"}
              </button>
            </form>
          ) : (
            <button
              type="button"
              disabled={pending}
              onClick={() => {
                setNaming(true);
                setLoadError("");
              }}
              className="mt-3 inline-flex h-10 items-center gap-2 rounded-xl border border-[#e4e7ee] px-3 text-sm text-[#344054] disabled:opacity-40"
            >
              新建文件夹
            </button>
          )}

          <div className="mt-4 flex justify-end gap-3">
            <button
              type="button"
              disabled={pending}
              onClick={onCancel}
              className="h-10 rounded-xl border border-[#e4e7ee] px-4 text-sm disabled:opacity-40"
            >
              取消
            </button>
            <button
              type="button"
              disabled={pending || (!isCopy && sameAsSource) || blockedSelected}
              onClick={() => onConfirm(selectedNormalized)}
              className="h-10 rounded-xl bg-ink px-4 text-sm font-medium text-white disabled:opacity-50"
            >
              {pending ? (isCopy ? "正在复制" : "正在移动") : isCopy ? "复制到此" : "移动到此"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
