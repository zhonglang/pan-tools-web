import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate } from "react-router-dom";
import {
  api,
  asBaiduRiskVerify,
  type BaiduRiskVerifyDetail,
  type CopyTargetResult,
  type DirEntry,
  type DownloadTask,
  type LinkedRenameMember,
  type PanAccount,
  type UploadTask,
  type User,
} from "../api";
import { planBatchRename, type BatchRenameSide } from "../batchRename";
import AccountRail from "../components/AccountRail";
import CopyToPicker from "../components/CopyToPicker";
import FolderPicker, { type FolderCrumb } from "../components/FolderPicker";
import MoveToPicker from "../components/MoveToPicker";
import SearchInput from "../components/SearchInput";
import TablePager, { PAGE_SIZE, pageOf } from "../components/TablePager";
import { workbookText } from "../sheets";

function formatBytes(value: number) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? size : size.toFixed(2)} ${units[unit]}`;
}

function downloadLabel(task: DownloadTask) {
  if (task.status === "running" && task.phase === "list") return `正在读取「${task.name}」`;
  if (task.status === "running") return `正在下载「${task.name}」`;
  if (task.status === "done") return `已保存到 ${task.directory ?? task.name}`;
  if (task.status === "cancelled") return `已取消「${task.name}」`;
  return task.error || "下载失败";
}

function uploadLabel(task: UploadTask) {
  if (task.status === "running") return `正在上传「${task.name}」`;
  if (task.status === "done") return `已上传「${task.name}」`;
  if (task.status === "cancelled") return `已取消「${task.name}」`;
  return task.error || "上传失败";
}

type BrowseMemory = {
  accountId: number;
  directory: string;
  trail: { name: string; path: string }[];
};

function browseStorageKey(userId: number) {
  return `pan-tools:transfer:browse:${userId}`;
}

function loadBrowseMemory(userId: number): BrowseMemory | null {
  try {
    const raw = localStorage.getItem(browseStorageKey(userId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<BrowseMemory>;
    if (typeof parsed.accountId !== "number" || typeof parsed.directory !== "string") return null;
    const trail = Array.isArray(parsed.trail)
      ? parsed.trail.filter(
          (item): item is { name: string; path: string } =>
            !!item && typeof item.name === "string" && typeof item.path === "string",
        )
      : [{ name: "根目录", path: "/" }];
    return { accountId: parsed.accountId, directory: parsed.directory, trail: trail.length ? trail : [{ name: "根目录", path: "/" }] };
  } catch {
    return null;
  }
}

function saveBrowseMemory(userId: number, memory: BrowseMemory) {
  try {
    localStorage.setItem(browseStorageKey(userId), JSON.stringify(memory));
  } catch {
    /* ignore quota / private mode */
  }
}

type TableSort = { key: "name" | "size" | "created" | "modified"; dir: "asc" | "desc" };

function compareEntries(left: DirEntry, right: DirEntry, sort: TableSort | null) {
  if (sort === null) {
    if (left.is_dir !== right.is_dir) return left.is_dir ? -1 : 1;
    return left.name.localeCompare(right.name, "zh-CN");
  }
  const factor = sort.dir === "asc" ? 1 : -1;
  if (sort.key === "name") {
    const byName = left.name.localeCompare(right.name, "zh-CN");
    if (byName !== 0) return byName * factor;
    return left.path.localeCompare(right.path, "zh-CN");
  }
  if (sort.key === "size") {
    const leftSize = left.is_dir || left.size == null ? null : left.size;
    const rightSize = right.is_dir || right.size == null ? null : right.size;
    if (leftSize == null && rightSize == null) return left.name.localeCompare(right.name, "zh-CN");
    if (leftSize == null) return 1;
    if (rightSize == null) return -1;
    if (leftSize !== rightSize) return (leftSize - rightSize) * factor;
    return left.name.localeCompare(right.name, "zh-CN");
  }
  const leftTime = sort.key === "created" ? left.created_at : left.modified_at;
  const rightTime = sort.key === "created" ? right.created_at : right.modified_at;
  if (leftTime == null && rightTime == null) return left.name.localeCompare(right.name, "zh-CN");
  if (leftTime == null) return 1;
  if (rightTime == null) return -1;
  if (leftTime !== rightTime) return (leftTime - rightTime) * factor;
  return left.name.localeCompare(right.name, "zh-CN");
}

function formatEntrySize(entry: DirEntry) {
  if (entry.is_dir || entry.size == null) return "--";
  return formatBytes(entry.size);
}

function formatStamp(value: number | null) {
  if (value == null) return "--";
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(value * 1000));
}

function fileKind(entry: DirEntry) {
  if (entry.is_dir) return "文件夹";
  const dot = entry.name.lastIndexOf(".");
  if (dot <= 0 || dot === entry.name.length - 1) return "文件";
  return entry.name.slice(dot + 1).toUpperCase();
}

function crumbs(directory: string) {
  const items = [{ name: "根目录", path: "/" }];
  if (directory === "/") return items;
  let current = "";
  for (const part of directory.split("/").filter(Boolean)) {
    current += `/${part}`;
    items.push({ name: part, path: current });
  }
  return items;
}

function parentOf(directory: string) {
  if (directory === "/") return null;
  const parent = directory.slice(0, directory.lastIndexOf("/"));
  return parent || "/";
}

const SHARE_URL = /https?:\/\/(?:pan\.baidu\.com\/s\/1[0-9A-Za-z_-]+|pan\.quark\.cn\/s\/[0-9A-Za-z]+|pan\.xunlei\.com\/s\/[0-9A-Za-z_-]+)(?:\?[^\s\u00a0]*)?/;
const SHARE_CAPTION = /通过百度网盘分享|通过夸克网盘|我用夸克网盘|超级会员/;
const SHARE_FOOTER = /复制这段内容|即可获取|点击链接或复制整段内容|提取码\s*[:：]\s*[0-9A-Za-z]{4}/;
const SHARE_TITLE = /分享的文件\s*[:：]\s*(.+)\s*$/m;
const QUARK_TITLE = /分享了「([^」]+)」/;

type ShareProvider = "baidu" | "quark" | "xunlei" | "unknown";
type RecognizedShare = { title: string | null; url: string; provider: ShareProvider };

function shareProvider(url: string): ShareProvider {
  if (url.includes("pan.quark.cn")) return "quark";
  if (url.includes("pan.xunlei.com")) return "xunlei";
  if (url.includes("pan.baidu.com")) return "baidu";
  return "unknown";
}

function usesFileId(provider: string | undefined) {
  return provider === "quark" || provider === "xunlei";
}

function recognizeShares(text: string): RecognizedShare[] {
  const lines = text.split(/\r?\n/);
  const found: { index: number; item: RecognizedShare }[] = [];
  lines.forEach((line, index) => {
    const url = line.match(SHARE_URL)?.[0];
    if (!url) return;
    const around: string[] = [];
    for (let cursor = index - 1; cursor >= 0 && lines[cursor].trim() && !SHARE_URL.test(lines[cursor]); cursor -= 1) {
      if (!SHARE_CAPTION.test(lines[cursor])) break;
      around.push(lines[cursor]);
    }
    for (let cursor = index + 1; cursor < lines.length && lines[cursor].trim() && !SHARE_URL.test(lines[cursor]); cursor += 1) {
      if (!SHARE_FOOTER.test(lines[cursor])) break;
      around.push(lines[cursor]);
    }
    const block = [...around, line].join("\n");
    const title = block.match(SHARE_TITLE)?.[1]?.trim() || block.match(QUARK_TITLE)?.[1]?.trim() || null;
    found.push({
      index,
      item: { title, url, provider: shareProvider(url) },
    });
  });
  const seen = new Set<string>();
  return found
    .sort((left, right) => left.index - right.index)
    .map((entry) => entry.item)
    .filter((item) => {
      const identity = item.url.match(/pan\.baidu\.com\/s\/1([0-9A-Za-z_-]+)/)?.[1]
        || item.url.match(/pan\.quark\.cn\/s\/([0-9A-Za-z]+)/)?.[1]
        || item.url.match(/pan\.xunlei\.com\/s\/([0-9A-Za-z_-]+)/)?.[1]
        || item.url;
      if (seen.has(identity)) return false;
      seen.add(identity);
      return true;
    });
}

function Spinner({ light = false }: { light?: boolean }) {
  return (
    <span
      className={`inline-block h-4 w-4 shrink-0 animate-spin rounded-full border-2 ${
        light ? "border-white/40 border-t-white" : "border-[#d0d5dd] border-t-primary"
      }`}
      aria-hidden="true"
    />
  );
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

function FileIcon() {
  return (
    <svg viewBox="0 0 24 24" className="h-5 w-5 shrink-0 text-ink/35" aria-hidden="true">
      <path
        fill="currentColor"
        d="M7 3.5h6.2L19 9.2V20a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 6 20V5A1.5 1.5 0 0 1 7.5 3.5H7Zm6 1.8V9h3.8L13 5.3Z"
      />
    </svg>
  );
}

function FileNameLabel({ name, icon, children }: { name: string; icon: ReactNode; children?: ReactNode }) {
  const textRef = useRef<HTMLSpanElement>(null);
  const [tip, setTip] = useState<{ left: number; top: number } | null>(null);

  useEffect(() => {
    if (!tip) return;
    const hide = () => setTip(null);
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
    };
  }, [tip]);

  return (
    <span
      className="flex min-w-0 flex-1 items-center gap-1.5"
      onMouseEnter={(event) => {
        const text = textRef.current;
        if (!text || text.scrollWidth <= text.clientWidth + 1) return;
        const rect = event.currentTarget.getBoundingClientRect();
        setTip({ left: rect.left, top: rect.bottom + 6 });
      }}
      onMouseLeave={() => setTip(null)}
    >
      <span className="shrink-0">{icon}</span>
      <span ref={textRef} className="min-w-0 flex-1 truncate font-medium text-[#1f2430]">
        {name}
      </span>
      {children}
      {tip
        ? createPortal(
            <span
              role="tooltip"
              className="pointer-events-none fixed z-[80] max-w-lg break-all rounded-lg bg-[#1f2430] px-2.5 py-1.5 text-xs font-medium leading-5 text-white shadow-lg"
              style={{ left: tip.left, top: tip.top }}
            >
              {name}
            </span>,
            document.body,
          )
        : null}
    </span>
  );
}

function CopyIcon() {
  return (
    <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" aria-hidden="true">
      <rect x="9" y="3" width="11" height="14" rx="2" stroke="currentColor" strokeWidth="1.75" />
      <rect x="4" y="7" width="11" height="14" rx="2" stroke="currentColor" strokeWidth="1.75" />
    </svg>
  );
}

function MoreIcon() {
  return (
    <svg viewBox="0 0 24 24" className="h-4 w-4" fill="currentColor" aria-hidden="true">
      <circle cx="6" cy="12" r="1.6" />
      <circle cx="12" cy="12" r="1.6" />
      <circle cx="18" cy="12" r="1.6" />
    </svg>
  );
}

export default function TransferPage({ user }: { user: User }) {
  const navigate = useNavigate();
  const [accounts, setAccounts] = useState<PanAccount[]>([]);
  const [accountId, setAccountId] = useState<number | null>(null);
  const [directory, setDirectory] = useState("/");
  const [page, setPage] = useState(1);
  const [tableSort, setTableSort] = useState<TableSort | null>(null);
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const [entries, setEntries] = useState<DirEntry[]>([]);
  const [query, setQuery] = useState("");
  const [keyword, setKeyword] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [links, setLinks] = useState("");
  const [error, setError] = useState("");
  const [dialogError, setDialogError] = useState("");
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState(false);
  const [composer, setComposer] = useState(false);
  const [importMode, setImportMode] = useState<"manual" | "table">("manual");
  const [renameAfter, setRenameAfter] = useState(false);
  const [intervalMin, setIntervalMin] = useState(3);
  const [intervalMax, setIntervalMax] = useState(6);
  const [targetPath, setTargetPath] = useState("/");
  const [targetTrail, setTargetTrail] = useState<FolderCrumb[]>([{ name: "根目录", path: "/" }]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [sheetName, setSheetName] = useState("");
  const [sheetOver, setSheetOver] = useState(false);
  const [busyPath, setBusyPath] = useState<string | null>(null);
  const [downloadingPaths, setDownloadingPaths] = useState<Record<string, boolean>>({});
  const [renameTarget, setRenameTarget] = useState<DirEntry | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [linkedRename, setLinkedRename] = useState(false);
  const [linkedPrimaries, setLinkedPrimaries] = useState<LinkedRenameMember[]>([]);
  const [notice, setNotice] = useState("");
  const renameLock = useRef(false);
  const renameTargetRef = useRef<DirEntry | null>(null);
  renameTargetRef.current = renameTarget;
  const [deleteTarget, setDeleteTarget] = useState<DirEntry | null>(null);
  const [riskVerify, setRiskVerify] = useState<{
    detail: BaiduRiskVerifyDetail;
    retry: () => Promise<void>;
  } | null>(null);
  const [riskCode, setRiskCode] = useState("");
  const [riskError, setRiskError] = useState("");
  const [riskSending, setRiskSending] = useState(false);
  const [riskChecking, setRiskChecking] = useState(false);
  const [riskSent, setRiskSent] = useState(false);
  const [copyTarget, setCopyTarget] = useState<DirEntry | null>(null);
  const [copyPending, setCopyPending] = useState(false);
  const [copyError, setCopyError] = useState("");
  const [copyFailures, setCopyFailures] = useState<CopyTargetResult[]>([]);
  const [mkdirOpen, setMkdirOpen] = useState(false);
  const [mkdirName, setMkdirName] = useState("");
  const [mkdirPending, setMkdirPending] = useState(false);
  const [downloads, setDownloads] = useState<DownloadTask[]>([]);
  const [uploads, setUploads] = useState<UploadTask[]>([]);
  const [uploadMenu, setUploadMenu] = useState(false);
  const [uploadChooserDest, setUploadChooserDest] = useState<string | null>(null);
  const uploadDestRef = useRef("/");
  const uploadFileInput = useRef<HTMLInputElement>(null);
  const uploadFolderInput = useRef<HTMLInputElement>(null);
  const prevUploadStatus = useRef<Record<number, string>>({});
  const [checked, setChecked] = useState<Record<string, DirEntry>>({});
  const [period, setPeriod] = useState(0);
  const [shareDefaults, setShareDefaults] = useState({ baidu: "", quark: "", xunlei: "" });
  const [shareOpen, setShareOpen] = useState(false);
  const [shareMode, setShareMode] = useState<"separate" | "combined">("separate");
  const [visibility, setVisibility] = useState<"public" | "private">("public");
  const [shareCode, setShareCode] = useState("");
  const [shareDialogError, setShareDialogError] = useState("");
  const [sharePending, setSharePending] = useState(false);
  const [batchRenameOpen, setBatchRenameOpen] = useState(false);
  const [batchSide, setBatchSide] = useState<BatchRenameSide>("front");
  const [batchStart, setBatchStart] = useState("");
  const [batchError, setBatchError] = useState("");
  const [mobileActionEntry, setMobileActionEntry] = useState<DirEntry | null>(null);
  const [openMorePath, setOpenMorePath] = useState<string | null>(null);

  useEffect(() => {
    if (!openMorePath) return;
    const close = () => setOpenMorePath(null);
    window.addEventListener("click", close);
    return () => window.removeEventListener("click", close);
  }, [openMorePath]);
  const [batchPending, setBatchPending] = useState(false);
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false);
  const [batchDeletePending, setBatchDeletePending] = useState(false);
  const [moveTargets, setMoveTargets] = useState<DirEntry[]>([]);
  const [movePending, setMovePending] = useState(false);
  const [moveError, setMoveError] = useState("");
  const [batchCopyTargets, setBatchCopyTargets] = useState<DirEntry[]>([]);
  const [batchCopyPending, setBatchCopyPending] = useState(false);
  const [batchCopyError, setBatchCopyError] = useState("");
  const [batchCopyFailures, setBatchCopyFailures] = useState<CopyTargetResult[]>([]);
  const [shareResult, setShareResult] = useState<{ name: string; url: string; password: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [toast, setToast] = useState("");
  const toastTimer = useRef(0);
  const sheetInput = useRef<HTMLInputElement>(null);
  const [reloadKey, setReloadKey] = useState(0);

  function showToast(message: string) {
    setToast(message);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(""), 1800);
  }

  async function copyName(name: string) {
    try {
      await navigator.clipboard.writeText(name);
      showToast("已复制");
    } catch {
      showToast("复制失败");
    }
  }

  const account = accounts.find((item) => item.id === accountId) ?? null;
  const canBrowse = (account?.provider === "baidu" || account?.provider === "quark" || account?.provider === "xunlei") && account.status === "valid";
  const [trail, setTrail] = useState<{ name: string; path: string }[]>([{ name: "根目录", path: "/" }]);

  useEffect(() => {
    api
      .accounts()
      .then((rows) => {
        setAccounts(rows);
        const remembered = loadBrowseMemory(user.id);
        const rememberedOk =
          remembered !== null && rows.some((row) => row.id === remembered.accountId);
        if (rememberedOk && remembered) {
          setAccountId(remembered.accountId);
          setDirectory(remembered.directory || "/");
          setTrail(remembered.trail);
          return;
        }
        setAccountId((current) => {
          if (current !== null && rows.some((row) => row.id === current)) return current;
          const first =
            rows.find(
              (row) =>
                (row.provider === "baidu" || row.provider === "quark" || row.provider === "xunlei") &&
                row.status === "valid",
            ) ?? rows[0];
          return first?.id ?? null;
        });
      })
      .catch((caught: Error) => setError(caught.message));
    api
      .linkedRenameConfig()
      .then((config) => {
        setLinkedPrimaries(config.members.filter((row) => row.is_primary));
      })
      .catch(() => setLinkedPrimaries([]));
    if (!user.paid_features) return;
    api
      .sharePasswords()
      .then((row) =>
        setShareDefaults({
          baidu: row.baidu_password ?? "",
          quark: row.quark_password ?? "",
          xunlei: row.xunlei_password ?? "",
        }),
      )
      .catch(() => setShareDefaults({ baidu: "", quark: "", xunlei: "" }));
  }, [user.id, user.paid_features]);

  useEffect(() => {
    if (accountId === null) return;
    saveBrowseMemory(user.id, { accountId, directory, trail });
  }, [accountId, directory, trail, user.id]);

  const hasRunningDownloads = downloads.some((task) => task.status === "running");
  const hasRunningUploads = uploads.some((task) => task.status === "running");

  useEffect(() => {
    let stopped = false;
    let timer = 0;
    async function tick() {
      try {
        const rows = await api.downloads();
        if (stopped) return;
        setDownloads(rows);
        if (rows.some((row) => row.status === "running")) {
          timer = window.setTimeout(tick, 1000);
        }
      } catch {
        if (!stopped && hasRunningDownloads) {
          timer = window.setTimeout(tick, 4000);
        }
      }
    }
    void tick();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [hasRunningDownloads]);

  useEffect(() => {
    let stopped = false;
    let timer = 0;
    async function tick() {
      try {
        const rows = await api.uploads();
        if (stopped) return;
        const previous = prevUploadStatus.current;
        let refresh = false;
        for (const row of rows) {
          const before = previous[row.id];
          if (before === "running" && row.status === "done") refresh = true;
          if (before === "running" && row.status === "failed" && row.error) setError(row.error);
          previous[row.id] = row.status;
        }
        setUploads(rows);
        if (refresh) setReloadKey((value) => value + 1);
        if (rows.some((row) => row.status === "running")) {
          timer = window.setTimeout(tick, 1000);
        }
      } catch {
        if (!stopped && hasRunningUploads) {
          timer = window.setTimeout(tick, 4000);
        }
      }
    }
    void tick();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [hasRunningUploads]);

  const activeSearch = keyword.trim();
  const recursiveSearch = account?.provider !== "xunlei";
  const remoteSearchQuery = recursiveSearch ? activeSearch : "";
  const searchComposing = useRef(false);

  useEffect(() => {
    if (searchComposing.current) return;
    const trimmed = query.trim();
    if (!trimmed) {
      if (keyword) {
        setChecked({});
        setKeyword("");
      }
      return;
    }
    if (trimmed === keyword) return;
    if (!recursiveSearch) {
      setKeyword(trimmed);
      return;
    }
    const timer = window.setTimeout(() => {
      if (searchComposing.current) return;
      setChecked({});
      setKeyword(trimmed);
    }, 450);
    return () => window.clearTimeout(timer);
  }, [query, recursiveSearch, keyword]);

  useEffect(() => {
    if (accountId === null || !canBrowse) {
      setEntries([]);
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    const request = remoteSearchQuery
      ? api.searchFiles(accountId, directory, remoteSearchQuery)
      : api.files(accountId, directory);
    request
      .then((rows) => {
        if (cancelled) return;
        setEntries(rows);
        setSelected(null);
        setError("");
      })
      .catch((caught: Error) => {
        if (!cancelled) {
          setEntries([]);
          setError(caught.message);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [accountId, canBrowse, directory, reloadKey, remoteSearchQuery]);

  const recognized = useMemo(() => recognizeShares(links), [links]);

  const visible = useMemo(() => {
    const filtered =
      !recursiveSearch && activeSearch
        ? entries.filter((entry) => entry.name.toLowerCase().includes(activeSearch.toLowerCase()))
        : entries;
    return filtered.slice().sort((left, right) => compareEntries(left, right, tableSort));
  }, [activeSearch, entries, recursiveSearch, tableSort]);

  useEffect(() => {
    setPage(1);
  }, [accountId, directory, keyword]);

  const paged = pageOf(visible, page, pageSize);

  function openAccount(next: PanAccount) {
    setAccountId(next.id);
    setDirectory("/");
    setTrail([{ name: "根目录", path: "/" }]);
    setQuery("");
    setKeyword("");
    setComposer(false);
    setChecked({});
    setError("");
  }

  async function submitCopyTo(targets: string[]) {
    if (accountId === null || copyTarget === null || copyPending) return;
    setCopyPending(true);
    setCopyError("");
    setCopyFailures([]);
    try {
      const result = await api.copyFiles(accountId, {
        path: copyTarget.path,
        fs_id: copyTarget.fs_id,
        name: copyTarget.name,
        is_dir: copyTarget.is_dir,
        targets,
      });
      const failed = result.results.filter((row) => !row.ok);
      if (result.failed === 0) {
        setCopyTarget(null);
        showToast(`已复制到 ${result.succeeded} 个目录`);
      } else if (result.succeeded > 0) {
        setCopyFailures(failed);
        showToast(`已复制到 ${result.succeeded} 个目录`);
      } else {
        setCopyError(failed[0]?.error || "复制失败");
        setCopyFailures(failed);
      }
    } catch (caught) {
      setCopyError(caught instanceof Error ? caught.message : "复制失败");
    } finally {
      setCopyPending(false);
    }
  }

  async function submitBatchCopyTo(dest: string) {
    if (accountId === null || batchCopyTargets.length === 0 || batchCopyPending) return;
    setBatchCopyPending(true);
    setBatchCopyError("");
    setBatchCopyFailures([]);
    setError("");
    setNotice("");
    const currentAccount = accountId;
    const targets = [...batchCopyTargets];
    const items = targets.map((entry) => ({
      path: entry.path,
      fs_id: entry.fs_id,
      name: entry.name,
      is_dir: entry.is_dir,
    }));
    const applyResult = (result: { succeeded: number; failed: number; results: CopyTargetResult[] }) => {
      const failed = result.results.filter((row) => !row.ok);
      if (result.failed === 0) {
        setBatchCopyTargets([]);
        setBatchCopyError("");
        setBatchCopyFailures([]);
        setChecked((current) => {
          const next = { ...current };
          for (const entry of targets) delete next[entry.path];
          return next;
        });
        setReloadKey((value) => value + 1);
        showToast(targets.length === 1 ? `已复制「${targets[0].name}」` : `已复制 ${result.succeeded} 项`);
      } else if (result.succeeded > 0) {
        setBatchCopyFailures(failed);
        setReloadKey((value) => value + 1);
        showToast(`已复制 ${result.succeeded} 项，${result.failed} 项失败`);
      } else {
        setBatchCopyError(failed[0]?.error || "复制失败");
        setBatchCopyFailures(failed);
      }
    };
    try {
      const result = await api.copyFilesBatch(currentAccount, { items, dest });
      applyResult(result);
    } catch (caught) {
      const risk = asBaiduRiskVerify(caught);
      if (risk) {
        setBatchCopyTargets([]);
        setBatchCopyError("");
        setBatchCopyFailures([]);
        openRiskVerify(risk, async () => {
          const result = await api.copyFilesBatch(currentAccount, { items, dest });
          applyResult(result);
        });
      } else {
        setBatchCopyError(caught instanceof Error ? caught.message : "复制失败");
      }
    } finally {
      setBatchCopyPending(false);
    }
  }

  async function submitMoveTo(dest: string) {
    if (accountId === null || moveTargets.length === 0 || movePending) return;
    setMovePending(true);
    setMoveError("");
    setError("");
    setNotice("");
    const currentAccount = accountId;
    const targets = [...moveTargets];
    const paths = targets.map((entry) => entry.path);
    const sourceDir = directory;
    const successText = targets.length === 1 ? `已移动「${targets[0].name}」` : `已移动 ${targets.length} 项`;
    const onMoved = () => {
      setMoveTargets([]);
      setMoveError("");
      setChecked((current) => {
        const next = { ...current };
        for (const path of paths) delete next[path];
        return next;
      });
      setReloadKey((value) => value + 1);
      showToast(successText);
    };
    try {
      await api.moveFiles(currentAccount, paths, dest, sourceDir);
      onMoved();
    } catch (caught) {
      const risk = asBaiduRiskVerify(caught);
      if (risk) {
        setMoveTargets([]);
        setMoveError("");
        openRiskVerify(risk, async () => {
          await api.moveFiles(currentAccount, paths, dest, sourceDir);
          onMoved();
        });
      } else {
        setMoveError(caught instanceof Error ? caught.message : "移动失败");
      }
    } finally {
      setMovePending(false);
    }
  }

  async function shareEntry(entry: DirEntry) {
    if (accountId === null || busyPath) return;
    setBusyPath(entry.path);
    setError("");
    try {
      const shared = await api.shareFile(accountId, { fs_id: entry.fs_id, path: entry.path, name: entry.name });
      setCopied(false);
      setShareResult({ name: entry.name, url: shared.url, password: shared.password });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "分享失败");
    } finally {
      setBusyPath(null);
    }
  }

  function setDownloading(path: string, active: boolean) {
    setDownloadingPaths((current) => {
      if (active) return { ...current, [path]: true };
      if (!current[path]) return current;
      const next = { ...current };
      delete next[path];
      return next;
    });
  }

  async function downloadEntry(entry: DirEntry) {
    if (accountId === null || busyPath || downloadingPaths[entry.path]) return;
    setError("");
    setDownloading(entry.path, true);
    if (!entry.is_dir) {
      let cleared = false;
      const clear = () => {
        if (cleared) return;
        cleared = true;
        setDownloading(entry.path, false);
      };
      const timer = window.setTimeout(clear, 2200);
      api.downloadFile(
        accountId,
        entry.path,
        (message) => {
          window.clearTimeout(timer);
          clear();
          setError(message);
        },
        entry.name,
      );
      return;
    }
    try {
      const task = await api.startDownload(accountId, entry.path);
      setDownloads((current) => [task, ...current.filter((item) => item.id !== task.id)]);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "下载失败");
    } finally {
      setDownloading(entry.path, false);
    }
  }

  async function cancelDownload(id: number) {
    try {
      const task = await api.cancelDownload(id);
      setDownloads((current) => current.map((item) => (item.id === id ? task : item)));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "取消失败");
    }
  }

  function openUploadPicker(dest: string, kind: "file" | "folder") {
    if (!canBrowse || accountId === null) {
      setError("请先选择有效网盘账号");
      return;
    }
    uploadDestRef.current = dest;
    setUploadMenu(false);
    if (kind === "folder") uploadFolderInput.current?.click();
    else uploadFileInput.current?.click();
  }

  async function onUploadSelected(fileList: FileList | null) {
    if (accountId === null || !fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    setError("");
    try {
      const task = await api.uploadFiles(accountId, uploadDestRef.current, files);
      prevUploadStatus.current[task.id] = task.status;
      setUploads((current) => [task, ...current.filter((row) => row.id !== task.id)]);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "上传失败");
    } finally {
      if (uploadFileInput.current) uploadFileInput.current.value = "";
      if (uploadFolderInput.current) uploadFolderInput.current.value = "";
    }
  }

  async function cancelUpload(id: number) {
    try {
      const task = await api.cancelUpload(id);
      setUploads((current) => current.map((item) => (item.id === id ? task : item)));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "取消失败");
    }
  }

  async function confirmMkdir() {
    if (accountId === null || mkdirPending) return;
    const name = mkdirName.trim();
    if (!name || name === "." || name === ".." || name.includes("/") || name.includes("\\")) {
      setError("名称无效");
      return;
    }
    setMkdirPending(true);
    setError("");
    try {
      await api.createFolder(accountId, directory, name);
      setMkdirOpen(false);
      setReloadKey((value) => value + 1);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "新建文件夹失败");
    } finally {
      setMkdirPending(false);
    }
  }

  function cancelRename() {
    if (renameLock.current) return;
    setRenameTarget(null);
    setLinkedRename(false);
  }

  async function confirmRename() {
    if (accountId === null || renameTarget === null || busyPath || renameLock.current) return;
    const target = renameTarget;
    const account = accountId;
    const useLinked = linkedRename;
    const name = renameValue.trim();
    if (name === target.name) {
      setRenameTarget(null);
      setLinkedRename(false);
      return;
    }
    if (!name || name === "." || name === ".." || name.includes("/") || name.includes("\\")) {
      setError("名称无效");
      return;
    }
    renameLock.current = true;
    setBusyPath(target.path);
    setError("");
    setNotice("");
    try {
      if (useLinked) {
        const result = await api.linkedRename(account, target.path, target.name, name);
        if (result.failed > 0) {
          setError(result.errors[0] || "部分关联重命名失败");
        } else {
          setNotice("已关联改名");
        }
      } else {
        await api.renameFile(account, target.path, name);
      }
      setRenameTarget(null);
      setLinkedRename(false);
      setReloadKey((value) => value + 1);
    } catch (caught) {
      const risk = asBaiduRiskVerify(caught);
      if (risk && !useLinked) {
        setRenameTarget(null);
        setLinkedRename(false);
        openRiskVerify(risk, async () => {
          await api.renameFile(account, target.path, name);
          setReloadKey((value) => value + 1);
        });
      } else {
        setError(caught instanceof Error ? caught.message : "重命名失败");
      }
    } finally {
      renameLock.current = false;
      setBusyPath(null);
    }
  }

  const onPrimaryLinkedDir = linkedPrimaries.some(
    (row) => accountId === row.account_id && directory === row.directory,
  );

  function openRiskVerify(detail: BaiduRiskVerifyDetail, retry: () => Promise<void>) {
    setRiskVerify({ detail, retry });
    setRiskCode("");
    setRiskError("");
    setRiskSending(false);
    setRiskChecking(false);
    setRiskSent(false);
    setError("");
  }

  async function confirmDelete() {
    if (accountId === null || deleteTarget === null || busyPath) return;
    const target = deleteTarget;
    const account = accountId;
    setBusyPath(target.path);
    setError("");
    try {
      await api.deleteFile(account, target.path);
      setDeleteTarget(null);
      setReloadKey((value) => value + 1);
    } catch (caught) {
      const risk = asBaiduRiskVerify(caught);
      if (risk) {
        setDeleteTarget(null);
        openRiskVerify(risk, async () => {
          await api.deleteFile(account, target.path);
          setReloadKey((value) => value + 1);
        });
      } else {
        setError(caught instanceof Error ? caught.message : "删除失败");
      }
    } finally {
      setBusyPath(null);
    }
  }

  async function sendRiskCode() {
    if (accountId === null || riskVerify === null || riskSending) return;
    setRiskSending(true);
    setRiskError("");
    try {
      await api.sendBaiduRiskVerify(accountId, riskVerify.detail.authwidget, "sms");
      setRiskSent(true);
    } catch (caught) {
      setRiskError(caught instanceof Error ? caught.message : "验证码发送失败");
    } finally {
      setRiskSending(false);
    }
  }

  async function submitRiskVerify() {
    if (accountId === null || riskVerify === null || riskChecking) return;
    const code = riskCode.trim();
    if (!code) {
      setRiskError("请输入验证码");
      return;
    }
    setRiskChecking(true);
    setRiskError("");
    const pending = riskVerify;
    try {
      await api.checkBaiduRiskVerify(accountId, pending.detail.authwidget, code, "sms");
      try {
        await pending.retry();
        setRiskVerify(null);
        setNotice("安全验证通过，操作已完成");
      } catch (retryError) {
        const risk = asBaiduRiskVerify(retryError);
        if (risk) {
          openRiskVerify(risk, pending.retry);
          setRiskError("仍需验证，请重新获取验证码");
        } else {
          setRiskVerify(null);
          setError(retryError instanceof Error ? retryError.message : "操作失败");
        }
      }
    } catch (caught) {
      setRiskError(caught instanceof Error ? caught.message : "安全验证失败");
    } finally {
      setRiskChecking(false);
    }
  }

  function openDirectory(path: string, name?: string) {
    setDirectory(path);
    setQuery("");
    setKeyword("");
    setChecked({});
    if (!usesFileId(account?.provider)) return;
    setTrail((current) => {
      const index = current.findIndex((item) => item.path === path);
      if (index >= 0) return current.slice(0, index + 1);
      return [...current, { name: name || "文件夹", path }];
    });
  }

  async function loadSheet(file: File) {
    const lower = file.name.toLowerCase();
    if (!lower.endsWith(".xlsx") && !lower.endsWith(".xls") && !lower.endsWith(".csv")) {
      setDialogError("请上传 .xlsx、.xls 或 .csv 文件");
      return;
    }
    try {
      const text = await workbookText(file);
      setLinks(text);
      setSheetName(file.name);
      setDialogError(text.trim() ? "" : "这个表格里没有分享链接");
    } catch {
      setDialogError("这个表格无法读取");
    }
  }

  function linkNote(provider: RecognizedShare["provider"]) {
    if (provider === "unknown") return "无法识别";
    if (!account) return "";
    if (provider !== account.provider) {
      if (provider === "baidu") return "请使用百度账号";
      if (provider === "quark") return "请使用夸克账号";
      return "请使用迅雷账号";
    }
    return "";
  }

  async function submit() {
    if (accountId === null) return;
    const blocked = recognized.map((item) => linkNote(item.provider)).find(Boolean);
    if (blocked) {
      setDialogError(blocked);
      return;
    }
    setPending(true);
    setError("");
    try {
      const path = targetPath.trim() || directory;
      const label = usesFileId(account?.provider) ? targetTrail.map((item) => item.name).join(" / ") : path;
      const job = await api.createTransfer(accountId, path, links, label);
      navigate(`/jobs/${job.id}`);
    } catch (caught) {
      setDialogError(caught instanceof Error ? caught.message : "转存失败");
    } finally {
      setPending(false);
    }
  }

  function toggleCheck(entry: DirEntry) {
    setChecked((current) => {
      const next = { ...current };
      if (next[entry.path]) delete next[entry.path];
      else next[entry.path] = entry;
      return next;
    });
  }

  function selectMatching(targets: DirEntry[]) {
    setChecked((current) => {
      const next = { ...current };
      const allOn = targets.length > 0 && targets.every((entry) => next[entry.path]);
      for (const entry of targets) {
        if (allOn) delete next[entry.path];
        else next[entry.path] = entry;
      }
      return next;
    });
  }

  const listed = new Set(entries.map((entry) => entry.path));
  const folders = entries.filter((entry) => entry.is_dir);
  const pageRows = paged.rows;
  const pageSelected = pageRows.length > 0 && pageRows.every((entry) => checked[entry.path]);
  const pagePartial = pageRows.some((entry) => checked[entry.path]) && !pageSelected;
  const allFoldersSelected = folders.length > 0 && folders.every((entry) => checked[entry.path]);
  const chosen = Object.values(checked).filter((entry) => {
    if (usesFileId(account?.provider)) return listed.has(entry.path);
    const parentPath = entry.path.slice(0, entry.path.lastIndexOf("/")) || "/";
    return parentPath === directory;
  });
  const chosenPaths = new Set(chosen.map((entry) => entry.path));
  const renameTargets = entries.filter((entry) => chosenPaths.has(entry.path));
  const batchPlan = batchRenameOpen ? planBatchRename(renameTargets, batchSide, batchStart) : null;
  const baiduLocked = account?.provider === "baidu";
  const xunleiQuick = account?.provider === "xunlei";
  const columnCount = user.paid_features ? 7 : 6;

  async function confirmBatchDelete() {
    if (accountId === null || batchDeletePending || chosen.length === 0) return;
    setBatchDeletePending(true);
    setError("");
    setNotice("");
    const account = accountId;
    const targets = [...chosen];
    const paths = targets.map((entry) => entry.path);
    try {
      await api.deleteFiles(account, paths);
      setChecked({});
      setBatchDeleteOpen(false);
      setReloadKey((value) => value + 1);
      setNotice(`已删除 ${targets.length} 项`);
    } catch (caught) {
      const risk = asBaiduRiskVerify(caught);
      if (risk) {
        setBatchDeleteOpen(false);
        openRiskVerify(risk, async () => {
          await api.deleteFiles(account, paths);
          setChecked({});
          setReloadKey((value) => value + 1);
          setNotice(`已删除 ${targets.length} 项`);
        });
      } else {
        setError(caught instanceof Error ? caught.message : "删除失败");
        setReloadKey((value) => value + 1);
      }
    } finally {
      setBatchDeletePending(false);
    }
  }

  function openBatchRename() {
    setBatchSide("front");
    setBatchStart("");
    setBatchError("");
    setBatchRenameOpen(true);
  }

  async function submitBatchRename() {
    if (accountId === null || batchPending) return;
    const plan = planBatchRename(renameTargets, batchSide, batchStart);
    if (!plan.ok) {
      setBatchError(plan.error);
      return;
    }
    const rows = plan.rows.filter((row) => row.name !== row.item.name);
    for (const row of rows) {
      if (!row.name || row.name === "." || row.name === ".." || row.name.includes("/") || row.name.includes("\\")) {
        setBatchError(`「${row.item.name}」的新名称无效`);
        return;
      }
    }
    setBatchPending(true);
    setBatchError("");
    try {
      for (const row of rows) {
        await api.renameFile(accountId, row.item.path, row.name);
      }
      setChecked({});
      setBatchRenameOpen(false);
      setReloadKey((value) => value + 1);
    } catch (caught) {
      setBatchError(caught instanceof Error ? caught.message : "重命名失败");
      setReloadKey((value) => value + 1);
    } finally {
      setBatchPending(false);
    }
  }

  function openBatchShare() {
    setShareMode("separate");
    setVisibility(baiduLocked ? "private" : "public");
    const provider = account?.provider === "xunlei" ? "xunlei" : "quark";
    setShareCode(baiduLocked ? shareDefaults.baidu : shareDefaults[provider]);
    setShareDialogError("");
    setShareOpen(true);
  }

  function chooseVisibility(next: "public" | "private") {
    if (baiduLocked || xunleiQuick) return;
    setVisibility(next);
    setShareDialogError("");
    if (next === "private" && !shareCode.trim()) {
      setShareCode(account?.provider === "xunlei" ? shareDefaults.xunlei : shareDefaults.quark);
    }
  }

  async function submitBatchShare() {
    if (accountId === null) return;
    const targets = chosen.map((entry) => ({ fs_id: entry.fs_id, path: entry.path, name: entry.name }));
    if (targets.length === 0) {
      setShareDialogError("请选择要分享的文件");
      return;
    }
    const trimmed = shareCode.trim();
    if (!xunleiQuick && visibility === "private" && !/^[0-9A-Za-z]{4}$/.test(trimmed)) {
      setShareDialogError("提取码需要 4 位字母或数字");
      return;
    }
    setSharePending(true);
    setShareDialogError("");
    setError("");
    try {
      const label = usesFileId(account?.provider) ? trail.map((item) => item.name).join(" / ") : directory;
      const job = await api.createShare(
        accountId,
        directory,
        targets,
        period,
        xunleiQuick ? "public" : visibility,
        xunleiQuick || visibility !== "private" ? null : trimmed,
        label,
        shareMode,
      );
      setShareOpen(false);
      setChecked({});
      navigate(`/jobs/${job.id}`);
    } catch (caught) {
      setShareDialogError(caught instanceof Error ? caught.message : "分享失败");
    } finally {
      setSharePending(false);
    }
  }

  const parent = parentOf(directory);

  return (
    <div className="flex min-h-[calc(100dvh-7.75rem)] flex-col bg-canvas lg:h-dvh lg:min-h-0 lg:flex-row">
      <AccountRail accounts={accounts} accountId={accountId} onSelect={openAccount} />

      <section className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[#e8eaef] bg-white px-3 py-2.5 sm:gap-3 sm:px-4 sm:py-3">
          <SearchInput
            value={query}
            disabled={!canBrowse}
            placeholder={recursiveSearch ? "搜索当前目录及子目录（回车立即搜索）" : "搜索当前目录中的文件"}
            ariaLabel="搜索文件"
            className="w-full min-w-0 sm:min-w-[14rem] sm:max-w-md sm:flex-1"
            onCompositionChange={(composing) => {
              searchComposing.current = composing;
            }}
            onChange={(next) => setQuery(next)}
            onClear={() => {
              setQuery("");
              setKeyword("");
              setChecked({});
            }}
            onSubmit={() => {
              setChecked({});
              setKeyword(query.trim());
            }}
          />

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={!canBrowse}
              onClick={() => {
                setTargetPath(directory);
                setTargetTrail(usesFileId(account?.provider) ? trail : crumbs(directory));
                setDialogError("");
                setComposer(true);
              }}
              className="inline-flex h-9 shrink-0 items-center justify-center rounded-full bg-ink px-4 text-sm font-medium text-white shadow-xs transition hover:opacity-95 disabled:opacity-40"
            >
              转存分享
            </button>
            <div className="relative">
              <button
                type="button"
                disabled={!canBrowse || accountId === null}
                onClick={() => setUploadMenu((open) => !open)}
                className="inline-flex h-9 shrink-0 items-center justify-center gap-1 rounded-full border border-[#e4e7ee] bg-white px-3.5 text-sm font-medium text-[#344054] transition hover:border-[#cfd5e2] hover:bg-[#f9fafb] disabled:opacity-40"
              >
                上传
                <span className="text-xs text-[#98a2b3]" aria-hidden="true">
                  ▾
                </span>
              </button>
              {uploadMenu ? (
                <div className="absolute right-0 z-20 mt-1 w-36 overflow-hidden rounded-xl border border-[#e4e7ee] bg-white py-1 shadow-lg">
                  <button
                    type="button"
                    className="block w-full px-3 py-2 text-left text-sm text-[#344054] hover:bg-muted"
                    onClick={() => openUploadPicker(directory, "file")}
                  >
                    上传文件
                  </button>
                  <button
                    type="button"
                    className="block w-full px-3 py-2 text-left text-sm text-[#344054] hover:bg-muted"
                    onClick={() => openUploadPicker(directory, "folder")}
                  >
                    上传文件夹
                  </button>
                </div>
              ) : null}
            </div>
            <button
              type="button"
              disabled={!canBrowse || accountId === null}
              onClick={() => {
                setMkdirName("");
                setError("");
                setMkdirOpen(true);
              }}
              className="inline-flex h-9 shrink-0 items-center justify-center rounded-full border border-[#e4e7ee] bg-white px-3.5 text-sm font-medium text-[#344054] transition hover:border-[#cfd5e2] hover:bg-[#f9fafb] disabled:opacity-40"
            >
              新建目录
            </button>
            <button
              type="button"
              onClick={() => setReloadKey((value) => value + 1)}
              className="grid h-9 w-9 shrink-0 place-items-center rounded-full border border-[#e4e7ee] bg-white text-[#667085] transition hover:border-[#cfd5e2] hover:bg-[#f9fafb]"
              aria-label="刷新"
              title="刷新"
            >
              ↻
            </button>
          </div>
        </div>
        <input
          ref={uploadFileInput}
          type="file"
          multiple
          className="hidden"
          onChange={(event) => void onUploadSelected(event.target.files)}
        />
        <input
          ref={uploadFolderInput}
          type="file"
          multiple
          className="hidden"
          {...({ webkitdirectory: "", directory: "" } as Record<string, string>)}
          onChange={(event) => void onUploadSelected(event.target.files)}
        />

        {user.paid_features && chosen.length > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#ccfbf1] bg-[#f0fdfa] px-4 py-2 text-sm">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="font-medium text-primary-dark">
                已选 <span className="tabular-nums">{chosen.length}</span> 项
              </span>
              <button
                type="button"
                onClick={() => setChecked({})}
                className="text-xs text-[#667085] hover:text-[#1f2430]"
              >
                取消选择
              </button>
              {folders.length > 0 ? (
                <>
                  <span className="h-3.5 w-px bg-[#99f6e4]" />
                  <button
                    type="button"
                    disabled={!canBrowse || loading}
                    onClick={() => selectMatching(folders)}
                    className="text-xs font-medium text-primary-dark hover:underline disabled:opacity-40"
                  >
                    {allFoldersSelected ? "取消已选文件夹" : "全选文件夹"}
                  </button>
                </>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={!canBrowse}
                onClick={openBatchShare}
                className="inline-flex h-8 shrink-0 items-center justify-center whitespace-nowrap rounded-full bg-ink px-3.5 text-xs font-medium text-white disabled:opacity-40"
              >
                分享
              </button>
              <button
                type="button"
                disabled={!canBrowse || batchCopyPending}
                onClick={() => {
                  setError("");
                  setBatchCopyError("");
                  setBatchCopyFailures([]);
                  setBatchCopyTargets([...chosen]);
                }}
                className="inline-flex h-8 shrink-0 items-center justify-center whitespace-nowrap rounded-full border border-[#d0d5dd] bg-white px-3.5 text-xs font-medium text-[#344054] hover:bg-[#f9fafb] disabled:opacity-40"
              >
                复制
              </button>
              <button
                type="button"
                disabled={!canBrowse || movePending}
                onClick={() => {
                  setError("");
                  setMoveError("");
                  setMoveTargets([...chosen]);
                }}
                className="inline-flex h-8 shrink-0 items-center justify-center whitespace-nowrap rounded-full border border-[#d0d5dd] bg-white px-3.5 text-xs font-medium text-[#344054] hover:bg-[#f9fafb] disabled:opacity-40"
              >
                移动
              </button>
              <button
                type="button"
                disabled={!canBrowse}
                onClick={openBatchRename}
                className="inline-flex h-8 shrink-0 items-center justify-center whitespace-nowrap rounded-full border border-[#d0d5dd] bg-white px-3.5 text-xs font-medium text-[#344054] hover:bg-[#f9fafb] disabled:opacity-40"
              >
                重命名
              </button>
              <button
                type="button"
                disabled={!canBrowse || batchDeletePending}
                onClick={() => {
                  setError("");
                  setBatchDeleteOpen(true);
                }}
                className="inline-flex h-8 shrink-0 items-center justify-center whitespace-nowrap rounded-full border border-[#fecdca] bg-white px-3.5 text-xs font-medium text-[#b42318] hover:bg-[#fef3f2] disabled:opacity-40"
              >
                删除
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-3 border-b border-[#eef0f4] bg-white px-4 py-2 text-sm text-[#344054]">
            {activeSearch ? (
              <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                <span className="inline-flex items-center rounded-full bg-muted px-2.5 py-0.5 text-xs font-medium text-primary-dark">
                  {recursiveSearch ? `级联搜索：${activeSearch}` : `搜索：${activeSearch}`}
                </span>
                <span className="text-xs text-[#667085]">
                  {loading
                    ? recursiveSearch
                      ? "正在搜索当前目录及子目录…"
                      : "正在读取目录"
                    : recursiveSearch
                      ? `共找到 ${visible.length} 项（含子目录）`
                      : `当前目录共找到 ${visible.length} 项`}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setQuery("");
                    setKeyword("");
                    setChecked({});
                  }}
                  className="text-xs font-medium text-primary hover:underline"
                >
                  退出搜索
                </button>
              </div>
            ) : (
              <>
                <button
                  type="button"
                  disabled={parent === null}
                  onClick={() => parent && openDirectory(parent)}
                  className="inline-flex items-center gap-1 rounded-lg px-1 py-1 text-[#667085] disabled:opacity-35"
                >
                  <span aria-hidden="true">←</span>
                  返回
                </button>
                <span className="h-4 w-px bg-[#e4e7ee]" />
                <nav className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
                  {(usesFileId(account?.provider) ? trail : crumbs(directory)).map((crumb, index) => (
                    <span key={crumb.path} className="flex items-center gap-1">
                      {index > 0 ? <span className="text-[#d0d5dd]">/</span> : null}
                      <button
                        type="button"
                        className="inline-flex items-center gap-1 rounded-lg px-1.5 py-1 hover:bg-muted"
                        onClick={() => openDirectory(crumb.path)}
                      >
                        {index === 0 ? (
                          <svg viewBox="0 0 24 24" className="h-4 w-4 text-[#98a2b3]" aria-hidden="true">
                            <path fill="currentColor" d="M4 10.5 12 4l8 6.5V20a1 1 0 0 1-1 1h-5v-6H10v6H5a1 1 0 0 1-1-1v-9.5Z" />
                          </svg>
                        ) : null}
                        {crumb.name}
                      </button>
                    </span>
                  ))}
                </nav>
              </>
            )}
            <div className="flex shrink-0 items-center gap-2">
              {user.paid_features && !loading && folders.length > 0 ? (
                <button
                  type="button"
                  disabled={!canBrowse}
                  onClick={() => selectMatching(folders)}
                  className="inline-flex h-7 items-center rounded-full border border-[#e4e7ee] bg-white px-3 text-xs font-medium text-[#475467] hover:bg-[#f9fafb] disabled:opacity-40"
                >
                  {allFoldersSelected ? "取消已选文件夹" : "全选文件夹"}
                </button>
              ) : null}
              <span className="hidden text-xs text-[#98a2b3] md:inline">双击进入目录</span>
            </div>
          </div>
        )}

        {error ? <p className="mx-4 mt-3 rounded-xl bg-red-50 px-4 py-3 text-sm text-danger">{error}</p> : null}
        {notice ? <p className="mx-4 mt-3 rounded-xl bg-emerald-50 px-4 py-3 text-sm text-[#067647]">{notice}</p> : null}

        <div className="min-h-0 flex-1 overflow-auto">
          {account === null ? (
            <p className="px-6 py-16 text-sm text-[#667085]">左侧选择一个网盘，右侧会显示它的文件目录。</p>
          ) : !canBrowse ? (
            <p className="px-6 py-16 text-sm text-[#667085]">
              这个账号还不能浏览目录。请到
              <Link to="/settings?tab=accounts" className="font-medium text-primary-dark hover:underline">
                系统配置 · 网盘账号
              </Link>
              重新登录。
            </p>
          ) : (
            <>
              {/* Mobile card list */}
              <div className="divide-y divide-[#eef0f4] bg-white md:hidden">
                {loading ? (
                  <div className="flex items-center justify-center gap-2 px-4 py-12 text-sm text-[#667085]">
                    <Spinner />
                    <span>正在加载目录…</span>
                  </div>
                ) : visible.length === 0 ? (
                  <div className="px-4 py-14 text-center text-sm text-[#667085]">
                    {activeSearch ? "没有找到匹配的文件或文件夹。" : "当前目录为空。"}
                  </div>
                ) : (
                  paged.rows.map((entry) => {
                    const isRenaming = renameTarget?.path === entry.path;
                    const isBusy = busyPath === entry.path || Boolean(downloadingPaths[entry.path]);
                    return (
                      <div
                        key={entry.path}
                        className={`flex items-start gap-2 px-3 py-3 ${
                          checked[entry.path] ? "bg-primary/[0.06]" : "bg-white"
                        }`}
                      >
                        {user.paid_features ? (
                          <label className="grid h-10 w-8 shrink-0 place-items-center">
                            <input
                              type="checkbox"
                              checked={Boolean(checked[entry.path])}
                              aria-label={`选择 ${entry.name}`}
                              onChange={() => toggleCheck(entry)}
                              className="h-4 w-4 rounded accent-primary"
                            />
                          </label>
                        ) : null}

                        <div className="min-w-0 flex-1">
                          {isRenaming ? (
                            <div className="space-y-2 py-0.5">
                              <input
                                autoFocus
                                value={renameValue}
                                aria-label={`${linkedRename ? "关联重命名" : "重命名"} ${entry.name}`}
                                disabled={busyPath === entry.path}
                                onChange={(event) => setRenameValue(event.target.value)}
                                onKeyDown={(event) => {
                                  if (event.key === "Enter" && !event.nativeEvent.isComposing) {
                                    event.preventDefault();
                                    void confirmRename();
                                  } else if (event.key === "Escape") {
                                    event.preventDefault();
                                    cancelRename();
                                  }
                                }}
                                className={`h-9 w-full rounded-lg border bg-white px-2.5 text-sm font-medium text-[#1f2430] outline-none ${
                                  linkedRename ? "border-[#6941c6]" : "border-primary"
                                }`}
                              />
                              <div className="flex items-center gap-2">
                                <button
                                  type="button"
                                  disabled={busyPath === entry.path}
                                  onClick={() => void confirmRename()}
                                  className="h-8 rounded-lg bg-primary px-3 text-xs font-semibold text-white disabled:opacity-50"
                                >
                                  保存
                                </button>
                                <button
                                  type="button"
                                  disabled={busyPath === entry.path}
                                  onClick={cancelRename}
                                  className="h-8 rounded-lg border border-line bg-white px-3 text-xs font-semibold text-ink/70"
                                >
                                  取消
                                </button>
                              </div>
                            </div>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                if (entry.is_dir) openDirectory(entry.path, entry.name);
                                else setMobileActionEntry(entry);
                              }}
                              className="flex w-full items-start gap-2.5 py-0.5 text-left"
                            >
                              <span className="mt-0.5 shrink-0">{entry.is_dir ? <FolderIcon /> : <FileIcon />}</span>
                              <span className="min-w-0 flex-1">
                                <span className="flex items-center gap-1.5">
                                  <span className="line-clamp-2 break-all text-sm font-semibold leading-5 text-[#1f2430]">
                                    {entry.name}
                                  </span>
                                  {isBusy ? <Spinner /> : null}
                                </span>
                                <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[#667085]">
                                  <span
                                    className={`inline-flex rounded px-1.5 py-0.2 text-[11px] ${
                                      entry.is_dir ? "bg-[#fff4e8] text-[#f97316]" : "bg-[#f2f4f7] text-[#667085]"
                                    }`}
                                  >
                                    {fileKind(entry)}
                                  </span>
                                  {!entry.is_dir ? (
                                    <span className="tabular-nums">{formatEntrySize(entry)}</span>
                                  ) : null}
                                  {entry.modified_at ? (
                                    <span className="tabular-nums">{formatStamp(entry.modified_at)}</span>
                                  ) : null}
                                </span>
                                {activeSearch && entry.location ? (
                                  <span className="mt-0.5 block truncate text-[11px] text-[#98a2b3]">
                                    {entry.location}
                                  </span>
                                ) : null}
                              </span>
                            </button>
                          )}
                        </div>

                        {!isRenaming ? (
                          <button
                            type="button"
                            aria-label={`操作 ${entry.name}`}
                            onClick={() => setMobileActionEntry(entry)}
                            className="grid h-9 w-9 shrink-0 place-items-center rounded-xl text-[#667085] active:bg-muted"
                          >
                            <MoreIcon />
                          </button>
                        ) : null}
                      </div>
                    );
                  })
                )}
              </div>

              {/* Desktop file table */}
              <div className="hidden md:block">
                <table className="w-full table-fixed text-left text-sm">
              <thead className="sticky top-0 z-10 bg-[#f7f8fa] text-xs text-[#98a2b3]">
                <tr>
                  {user.paid_features ? (
                    <th className="w-10 bg-[#f7f8fa] px-3 py-3 font-medium">
                      <input
                        ref={(node) => {
                          if (node) node.indeterminate = pagePartial;
                        }}
                        type="checkbox"
                        checked={pageSelected}
                        disabled={loading || pageRows.length === 0}
                        aria-label="全选当前页"
                        onChange={() => selectMatching(pageRows)}
                      />
                    </th>
                  ) : null}
                  <th
                    className="sticky left-0 w-72 max-w-72 bg-[#f7f8fa] px-3 py-3 font-medium"
                    aria-sort={tableSort?.key === "name" ? (tableSort.dir === "asc" ? "ascending" : "descending") : "none"}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setTableSort((current) =>
                          current?.key === "name" ? { key: "name", dir: current.dir === "asc" ? "desc" : "asc" } : { key: "name", dir: "asc" },
                        );
                        setPage(1);
                      }}
                      className={`inline-flex items-center gap-1 ${tableSort?.key === "name" ? "text-[#344054]" : "hover:text-[#667085]"}`}
                    >
                      文件名
                      <span className="w-3 text-[10px]" aria-hidden="true">
                        {tableSort?.key === "name" ? (tableSort.dir === "asc" ? "↑" : "↓") : "↕"}
                      </span>
                    </button>
                  </th>
                  <th className="w-60 px-3 py-3 font-medium">操作</th>
                  <th className="w-36 px-3 py-3 font-medium">类型</th>
                  <th
                    className="w-28 px-3 py-3 font-medium"
                    aria-sort={tableSort?.key === "size" ? (tableSort.dir === "asc" ? "ascending" : "descending") : "none"}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setTableSort((current) =>
                          current?.key === "size"
                            ? { key: "size", dir: current.dir === "asc" ? "desc" : "asc" }
                            : { key: "size", dir: "asc" },
                        );
                        setPage(1);
                      }}
                      className={`inline-flex items-center gap-1 ${tableSort?.key === "size" ? "text-[#344054]" : "hover:text-[#667085]"}`}
                    >
                      大小
                      <span className="w-3 text-[10px]" aria-hidden="true">
                        {tableSort?.key === "size" ? (tableSort.dir === "asc" ? "↑" : "↓") : "↕"}
                      </span>
                    </button>
                  </th>
                  <th className="hidden w-40 px-3 py-3 font-medium md:table-cell" aria-sort={tableSort?.key === "created" ? (tableSort.dir === "asc" ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => {
                        setTableSort((current) =>
                          current?.key === "created"
                            ? { key: "created", dir: current.dir === "asc" ? "desc" : "asc" }
                            : { key: "created", dir: "asc" },
                        );
                        setPage(1);
                      }}
                      className={`inline-flex items-center gap-1 ${tableSort?.key === "created" ? "text-[#344054]" : "hover:text-[#667085]"}`}
                    >
                      创建时间
                      <span className="w-3 text-[10px]" aria-hidden="true">
                        {tableSort?.key === "created" ? (tableSort.dir === "asc" ? "↑" : "↓") : "↕"}
                      </span>
                    </button>
                  </th>
                  <th className="hidden w-40 px-3 py-3 font-medium md:table-cell" aria-sort={tableSort?.key === "modified" ? (tableSort.dir === "asc" ? "ascending" : "descending") : "none"}>
                    <button
                      type="button"
                      onClick={() => {
                        setTableSort((current) =>
                          current?.key === "modified"
                            ? { key: "modified", dir: current.dir === "asc" ? "desc" : "asc" }
                            : { key: "modified", dir: "asc" },
                        );
                        setPage(1);
                      }}
                      className={`inline-flex items-center gap-1 ${tableSort?.key === "modified" ? "text-[#344054]" : "hover:text-[#667085]"}`}
                    >
                      修改时间
                      <span className="w-3 text-[10px]" aria-hidden="true">
                        {tableSort?.key === "modified" ? (tableSort.dir === "asc" ? "↑" : "↓") : "↕"}
                      </span>
                    </button>
                  </th>
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr>
                    <td colSpan={columnCount} className="px-5 py-10 text-[#98a2b3]">
                      {recursiveSearch && activeSearch ? "正在搜索当前目录及子目录…" : "正在读取目录"}
                    </td>
                  </tr>
                ) : null}
                {!loading && visible.length === 0 ? (
                  <tr>
                    <td colSpan={columnCount} className="px-5 py-10 text-[#98a2b3]">
                      {activeSearch ? `未找到包含「${activeSearch}」的文件或文件夹` : "这个目录是空的。双击文件夹可以进入下一级。"}
                    </td>
                  </tr>
                ) : null}
                {!loading
                  ? paged.rows.map((entry) => (
                      <tr
                        key={entry.path}
                        role={entry.is_dir ? "button" : undefined}
                        tabIndex={entry.is_dir ? 0 : undefined}
                        aria-label={entry.is_dir ? `打开文件夹 ${entry.name}` : undefined}
                        onClick={() => setSelected(entry.path)}
                        onDoubleClick={() => {
                          if (entry.is_dir) openDirectory(entry.path, entry.name);
                        }}
                        onKeyDown={(event) => {
                          if (renameTarget?.path === entry.path) return;
                          if (entry.is_dir && event.key === "Enter") openDirectory(entry.path, entry.name);
                        }}
                        className={`group border-t border-[#f2f4f7] ${
                          selected === entry.path ? "bg-muted" : "bg-white hover:bg-[#fafafa]"
                        } ${entry.is_dir ? "cursor-pointer" : ""}`}
                      >
                        {user.paid_features ? (
                          <td
                            className="px-3"
                            onClick={(event) => event.stopPropagation()}
                            onDoubleClick={(event) => event.stopPropagation()}
                          >
                            <input
                              type="checkbox"
                              checked={Boolean(checked[entry.path])}
                              aria-label={`选择 ${entry.name}`}
                              onChange={() => toggleCheck(entry)}
                            />
                          </td>
                        ) : null}
                        <td
                          className={`sticky left-0 w-72 max-w-72 overflow-hidden px-3 py-3.5 ${
                            selected === entry.path ? "bg-muted" : "bg-white group-hover:bg-[#fafafa]"
                          }`}
                        >
                          <span className="flex w-full min-w-0 items-center gap-1.5">
                            {renameTarget?.path === entry.path ? (
                              <span className="shrink-0">{entry.is_dir ? <FolderIcon /> : <FileIcon />}</span>
                            ) : null}
                            {renameTarget?.path === entry.path ? (
                              <input
                                autoFocus
                                value={renameValue}
                                aria-label={`${linkedRename ? "关联重命名" : "重命名"} ${entry.name}`}
                                disabled={busyPath === entry.path}
                                onFocus={(event) => event.currentTarget.select()}
                                onClick={(event) => event.stopPropagation()}
                                onDoubleClick={(event) => event.stopPropagation()}
                                onChange={(event) => setRenameValue(event.target.value)}
                                onBlur={() => {
                                  const path = entry.path;
                                  window.setTimeout(() => {
                                    if (renameTargetRef.current?.path === path) cancelRename();
                                  }, 0);
                                }}
                                onKeyDown={(event) => {
                                  event.stopPropagation();
                                  if (event.key === "Enter" && !event.nativeEvent.isComposing) {
                                    event.preventDefault();
                                    void confirmRename();
                                  } else if (event.key === "Escape") {
                                    event.preventDefault();
                                    cancelRename();
                                  }
                                }}
                                className={`h-8 min-w-0 flex-1 rounded-lg border bg-white px-2 font-medium text-[#1f2430] outline-none disabled:opacity-60 ${
                                  linkedRename ? "border-[#6941c6]" : "border-[#d0d5dd]"
                                }`}
                              />
                            ) : (
                              <FileNameLabel name={entry.name} icon={entry.is_dir ? <FolderIcon /> : <FileIcon />}>
                                <button
                                  type="button"
                                  aria-label={`复制名称 ${entry.name}`}
                                  className={`shrink-0 text-[#98a2b3] hover:text-[#344054] ${
                                    selected === entry.path
                                      ? "opacity-100"
                                      : "opacity-0 pointer-events-none group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100"
                                  }`}
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    void copyName(entry.name);
                                  }}
                                  onDoubleClick={(event) => event.stopPropagation()}
                                >
                                  <CopyIcon />
                                </button>
                              </FileNameLabel>
                            )}
                            {busyPath === entry.path || downloadingPaths[entry.path] ? <Spinner /> : null}
                          </span>
                          {activeSearch && entry.location ? (
                            <span
                              title={entry.location}
                              className="mt-0.5 block truncate pl-6 text-xs text-[#98a2b3]"
                            >
                              {entry.location}
                            </span>
                          ) : null}
                        </td>
                        <td className="px-3 py-3.5">
                          <span
                            className={`flex items-center gap-3 whitespace-nowrap text-sm font-medium ${
                              selected === entry.path || downloadingPaths[entry.path]
                                ? "opacity-100"
                                : "opacity-0 pointer-events-none group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100"
                            }`}
                          >
                            <button
                              type="button"
                              className="text-[#12b76a] disabled:opacity-40"
                              disabled={busyPath === entry.path}
                              onClick={(event) => {
                                event.stopPropagation();
                                void shareEntry(entry);
                              }}
                              onDoubleClick={(event) => event.stopPropagation()}
                            >
                              分享
                            </button>
                            <button
                              type="button"
                              className="text-primary disabled:opacity-40"
                              disabled={busyPath === entry.path || Boolean(downloadingPaths[entry.path])}
                              onClick={(event) => {
                                event.stopPropagation();
                                void downloadEntry(entry);
                              }}
                              onDoubleClick={(event) => event.stopPropagation()}
                            >
                              {downloadingPaths[entry.path] ? "准备中…" : "下载"}
                            </button>
                            <button
                              type="button"
                              className="text-[#f79009] disabled:opacity-40"
                              disabled={busyPath === entry.path}
                              onMouseDown={(event) => event.preventDefault()}
                              onClick={(event) => {
                                event.stopPropagation();
                                setError("");
                                setNotice("");
                                setLinkedRename(false);
                                setRenameValue(entry.name);
                                setRenameTarget(entry);
                              }}
                              onDoubleClick={(event) => event.stopPropagation()}
                            >
                              重命名
                            </button>
                            <button
                              type="button"
                              className="text-[#0284c7] disabled:opacity-40"
                              disabled={busyPath === entry.path || movePending}
                              onClick={(event) => {
                                event.stopPropagation();
                                setError("");
                                setMoveError("");
                                setMoveTargets([entry]);
                              }}
                              onDoubleClick={(event) => event.stopPropagation()}
                            >
                              移动
                            </button>
                            <span className="relative z-20" onDoubleClick={(event) => event.stopPropagation()}>
                              <span className="group/more relative inline-flex">
                                <button
                                  type="button"
                                  aria-label="更多"
                                  title="更多"
                                  aria-expanded={openMorePath === entry.path}
                                  className={`grid h-7 w-7 place-items-center rounded-md text-[#667085] hover:bg-[#e8f3ff] hover:text-[#2f6fed] group-hover/more:bg-[#e8f3ff] group-hover/more:text-[#2f6fed] ${
                                    openMorePath === entry.path ? "bg-[#e8f3ff] text-[#2f6fed]" : ""
                                  }`}
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    setOpenMorePath((current) => (current === entry.path ? null : entry.path));
                                  }}
                                >
                                  <MoreIcon />
                                </button>
                                <span
                                  className={`absolute right-0 top-full z-30 pt-1 ${
                                    openMorePath === entry.path
                                      ? "visible opacity-100"
                                      : "invisible opacity-0 group-hover/more:visible group-hover/more:opacity-100 group-focus-within/more:visible group-focus-within/more:opacity-100"
                                  }`}
                                >
                                  <span className="block min-w-[7.5rem] rounded-xl border border-line bg-white py-1 shadow-lg">
                                    <button
                                      type="button"
                                      className="block w-full px-3 py-2 text-left text-sm text-[#0e7490] hover:bg-[#f8fafc] disabled:opacity-40"
                                      disabled={busyPath === entry.path}
                                      onClick={(event) => {
                                        event.stopPropagation();
                                        setCopyError("");
                                        setCopyFailures([]);
                                        setCopyTarget(entry);
                                      }}
                                    >
                                      复制到
                                    </button>
                                    {entry.is_dir ? (
                                      <button
                                        type="button"
                                        className="block w-full px-3 py-2 text-left text-sm text-[#0e7490] hover:bg-[#f8fafc] disabled:opacity-40"
                                        disabled={!canBrowse || busyPath === entry.path}
                                        onClick={(event) => {
                                          event.stopPropagation();
                                          setUploadChooserDest(entry.path);
                                        }}
                                      >
                                        上传到此
                                      </button>
                                    ) : null}
                                    {onPrimaryLinkedDir && entry.is_dir ? (
                                      <button
                                        type="button"
                                        className="block w-full px-3 py-2 text-left text-sm text-[#6941c6] hover:bg-[#f8fafc] disabled:opacity-40"
                                        disabled={busyPath === entry.path}
                                        onMouseDown={(event) => event.preventDefault()}
                                        onClick={(event) => {
                                          event.stopPropagation();
                                          setError("");
                                          setNotice("");
                                          setLinkedRename(true);
                                          setRenameValue(entry.name);
                                          setRenameTarget(entry);
                                        }}
                                      >
                                        关联重命名
                                      </button>
                                    ) : null}
                                    <button
                                      type="button"
                                      className="block w-full px-3 py-2 text-left text-sm text-[#f04438] hover:bg-[#f8fafc] disabled:opacity-40"
                                      disabled={busyPath === entry.path}
                                      onClick={(event) => {
                                        event.stopPropagation();
                                        setError("");
                                        setDeleteTarget(entry);
                                      }}
                                    >
                                      删除
                                    </button>
                                  </span>
                                </span>
                              </span>
                            </span>
                          </span>
                        </td>
                        <td className="w-36 px-3 py-3.5">
                          <span
                            className={`inline-flex rounded-md px-2 py-0.5 text-xs ${
                              entry.is_dir ? "bg-[#fff4e8] text-[#f97316]" : "bg-[#f2f4f7] text-[#667085]"
                            }`}
                          >
                            {fileKind(entry)}
                          </span>
                        </td>
                        <td className="w-28 whitespace-nowrap px-3 py-3.5 tabular-nums text-[#667085]">
                          {formatEntrySize(entry)}
                        </td>
                        <td className="hidden px-3 py-3.5 text-[#667085] md:table-cell">{formatStamp(entry.created_at)}</td>
                        <td className="hidden px-3 py-3.5 text-[#667085] md:table-cell">{formatStamp(entry.modified_at)}</td>
                      </tr>
                    ))
                  : null}
              </tbody>
            </table>
              </div>
            </>
          )}
        </div>
        {account !== null && canBrowse ? (
          <TablePager
            page={paged.page}
            total={visible.length}
            pageSize={pageSize}
            onPage={setPage}
            onPageSize={(size) => {
              setPageSize(size);
              setPage(1);
            }}
          />
        ) : null}
      </section>

      {mobileActionEntry ? (
        <div
          className="fixed inset-0 z-50 flex items-end bg-ink/45 backdrop-blur-[2px] md:hidden"
          role="presentation"
          onClick={() => setMobileActionEntry(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="文件操作"
            className="w-full rounded-t-2xl bg-white pb-[env(safe-area-inset-bottom)] shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start gap-2.5 border-b border-line px-4 py-3.5">
              <span className="mt-0.5 shrink-0">
                {mobileActionEntry.is_dir ? <FolderIcon /> : <FileIcon />}
              </span>
              <div className="min-w-0 flex-1">
                <p className="line-clamp-2 break-all text-sm font-bold text-ink">{mobileActionEntry.name}</p>
                <p className="mt-0.5 text-xs text-ink/50">
                  {fileKind(mobileActionEntry)}
                  {!mobileActionEntry.is_dir ? ` · ${formatEntrySize(mobileActionEntry)}` : ""}
                  {mobileActionEntry.modified_at ? ` · ${formatStamp(mobileActionEntry.modified_at)}` : ""}
                </p>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2 p-4">
              {mobileActionEntry.is_dir ? (
                <button
                  type="button"
                  onClick={() => {
                    const target = mobileActionEntry;
                    setMobileActionEntry(null);
                    openDirectory(target.path, target.name);
                  }}
                  className="col-span-2 flex h-11 items-center justify-center rounded-xl bg-primary text-sm font-bold text-white"
                >
                  打开目录
                </button>
              ) : null}
              <button
                type="button"
                disabled={busyPath === mobileActionEntry.path}
                onClick={() => {
                  const target = mobileActionEntry;
                  setMobileActionEntry(null);
                  void shareEntry(target);
                }}
                className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-[#12b76a] active:bg-muted disabled:opacity-45"
              >
                分享
              </button>
              <button
                type="button"
                disabled={busyPath === mobileActionEntry.path || Boolean(downloadingPaths[mobileActionEntry.path])}
                onClick={() => {
                  const target = mobileActionEntry;
                  setMobileActionEntry(null);
                  void downloadEntry(target);
                }}
                className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-primary active:bg-muted disabled:opacity-45"
              >
                {downloadingPaths[mobileActionEntry.path] ? "准备中…" : "下载"}
              </button>
              <button
                type="button"
                disabled={busyPath === mobileActionEntry.path}
                onClick={() => {
                  const target = mobileActionEntry;
                  setMobileActionEntry(null);
                  setError("");
                  setNotice("");
                  setLinkedRename(false);
                  setRenameValue(target.name);
                  setRenameTarget(target);
                }}
                className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-[#f79009] active:bg-muted disabled:opacity-45"
              >
                重命名
              </button>
              <button
                type="button"
                disabled={busyPath === mobileActionEntry.path || movePending}
                onClick={() => {
                  const target = mobileActionEntry;
                  setMobileActionEntry(null);
                  setError("");
                  setMoveError("");
                  setMoveTargets([target]);
                }}
                className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-[#0284c7] active:bg-muted disabled:opacity-45"
              >
                移动
              </button>
              <button
                type="button"
                disabled={busyPath === mobileActionEntry.path}
                onClick={() => {
                  const target = mobileActionEntry;
                  setMobileActionEntry(null);
                  setCopyError("");
                  setCopyFailures([]);
                  setCopyTarget(target);
                }}
                className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-[#0e7490] active:bg-muted disabled:opacity-45"
              >
                复制到
              </button>
              <button
                type="button"
                onClick={() => {
                  const target = mobileActionEntry;
                  setMobileActionEntry(null);
                  void copyName(target.name);
                }}
                className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-ink/80 active:bg-muted"
              >
                复制名称
              </button>
              {mobileActionEntry.is_dir ? (
                <button
                  type="button"
                  disabled={!canBrowse || busyPath === mobileActionEntry.path}
                  onClick={() => {
                    const target = mobileActionEntry;
                    setMobileActionEntry(null);
                    setUploadChooserDest(target.path);
                  }}
                  className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-[#0e7490] active:bg-muted disabled:opacity-45"
                >
                  上传到此
                </button>
              ) : null}
              {onPrimaryLinkedDir && mobileActionEntry.is_dir ? (
                <button
                  type="button"
                  disabled={busyPath === mobileActionEntry.path}
                  onClick={() => {
                    const target = mobileActionEntry;
                    setMobileActionEntry(null);
                    setError("");
                    setNotice("");
                    setLinkedRename(true);
                    setRenameValue(target.name);
                    setRenameTarget(target);
                  }}
                  className="flex h-11 items-center justify-center rounded-xl border border-line bg-[#fafcfb] text-sm font-semibold text-[#6941c6] active:bg-muted disabled:opacity-45"
                >
                  关联重命名
                </button>
              ) : null}
              <button
                type="button"
                disabled={busyPath === mobileActionEntry.path}
                onClick={() => {
                  const target = mobileActionEntry;
                  setMobileActionEntry(null);
                  setError("");
                  setDeleteTarget(target);
                }}
                className="col-span-2 flex h-11 items-center justify-center rounded-xl border border-red-200 bg-red-50/70 text-sm font-semibold text-danger active:bg-red-100 disabled:opacity-45"
              >
                删除
              </button>
            </div>
            <div className="border-t border-line px-4 py-2.5">
              <button
                type="button"
                onClick={() => setMobileActionEntry(null)}
                className="flex h-10 w-full items-center justify-center rounded-xl bg-muted text-sm font-semibold text-ink/75"
              >
                取消
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {composer ? (
        <div className="fixed inset-0 z-20 grid place-items-center bg-[#101828]/40 px-4 py-6" onClick={() => setComposer(false)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="transfer-title"
            className="max-h-[calc(100dvh-3rem)] w-full max-w-3xl overflow-y-auto rounded-2xl bg-white p-6 border border-line"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 id="transfer-title" className="text-xl font-semibold text-[#1f2430]">
                转存分享
              </h2>
              <button type="button" aria-label="关闭" onClick={() => setComposer(false)} className="grid h-8 w-8 place-items-center text-xl text-[#98a2b3]">
                ×
              </button>
            </div>

            <div className="mt-5 flex flex-wrap items-start justify-between gap-4">
              <div className="inline-flex rounded-xl bg-[#f2f4f7] p-1">
                <button
                  type="button"
                  onClick={() => setImportMode("manual")}
                  className={`rounded-lg px-4 py-1.5 text-sm font-medium ${importMode === "manual" ? "bg-ink text-white" : "text-[#667085]"}`}
                >
                  手动输入
                </button>
                <button
                  type="button"
                  onClick={() => setImportMode("table")}
                  className={`rounded-lg px-4 py-1.5 text-sm font-medium ${importMode === "table" ? "bg-ink text-white" : "text-[#667085]"}`}
                >
                  表格导入
                </button>
              </div>
              <div className="text-right">
                <button type="button" role="switch" aria-checked={renameAfter} onClick={() => setRenameAfter((value) => !value)} className="inline-flex items-center gap-2">
                  <span className={`relative h-6 w-11 rounded-full transition-colors ${renameAfter ? "bg-ink" : "bg-[#e4e7ee]"}`}>
                    <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow ${renameAfter ? "left-5" : "left-0.5"}`} />
                  </span>
                  <span className="text-sm font-medium text-[#344054]">转存后重命名</span>
                </button>
                <p className="mt-1 text-xs text-[#98a2b3]">转存成功后，使用文案中的标题进行重命名</p>
              </div>
            </div>

            {importMode === "manual" ? (
              <textarea
                className="mt-4 min-h-44 w-full rounded-xl border border-[#e4e7ee] px-4 py-3 text-sm leading-6 text-[#1f2430] outline-none placeholder:text-[#c0c5ce]"
                value={links}
                onChange={(event) => setLinks(event.target.value)}
                placeholder={"每行一个分享链接，支持附带提取码\n例: https://pan.baidu.com/s/1xxx 提取码: abcd\n\n支持粘贴包含描述文字的内容，系统会自动识别提取网盘链接"}
              />
            ) : (
              <button
                type="button"
                onClick={() => sheetInput.current?.click()}
                onDragOver={(event) => {
                  event.preventDefault();
                  setSheetOver(true);
                }}
                onDragLeave={() => setSheetOver(false)}
                onDrop={(event) => {
                  event.preventDefault();
                  setSheetOver(false);
                  const file = event.dataTransfer.files[0];
                  if (file) void loadSheet(file);
                }}
                className={`mt-4 flex min-h-44 w-full flex-col items-center justify-center rounded-xl border border-dashed px-6 py-8 ${
                  sheetOver ? "border-primary bg-muted" : "border-[#d9deea] bg-[#fbfbfe]"
                }`}
              >
                <span className="text-2xl text-[#b0b7c3]">↑</span>
                <span className="mt-3 text-sm font-medium text-[#667085]">{sheetName || "点击或拖拽 Excel / CSV 文件"}</span>
                <span className="mt-2 text-xs text-[#b0b7c3]">支持 .xlsx .xls .csv 格式</span>
              </button>
            )}
            <input
              ref={sheetInput}
              type="file"
              accept=".xlsx,.xls,.csv,text/csv"
              className="hidden"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void loadSheet(file);
                event.target.value = "";
              }}
            />
            {links.trim() ? (
              <div className="mt-3 rounded-xl border border-[#eef0f4] bg-[#f8f9fc] px-4 py-3 text-sm">
                <p className="text-xs text-[#98a2b3]">已识别 {recognized.length} 个链接</p>
                <ul className="mt-2 max-h-48 space-y-2 overflow-y-auto overscroll-contain pr-1">
                  {recognized.length === 0 ? <li className="text-[#98a2b3]">没有识别到分享链接</li> : null}
                  {recognized.map((item, index) => (
                    <li key={`${item.url}-${index}`} className="min-w-0">
                      {item.title ? <div className="truncate font-medium text-[#1f2430]">{item.title}</div> : null}
                      <div className="truncate text-[#667085]">
                        {linkNote(item.provider) ? `${linkNote(item.provider)} · ` : ""}
                        {item.url}
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <h3 className="mt-6 text-base font-semibold text-[#1f2430]">其它选项</h3>
            <div className="mt-3 flex items-center justify-between gap-4 rounded-xl border border-[#eef0f4] bg-[#fafafa] px-4 py-3">
              <div className="flex items-center gap-3">
                <span className="grid h-9 w-9 place-items-center rounded-full bg-white text-[#98a2b3]">⏱</span>
                <div>
                  <div className="text-sm font-medium text-[#1f2430]">转存间隔</div>
                  <div className="text-xs text-[#98a2b3]">每个任务之间的随机等待时间，建议设置 3~6 秒</div>
                </div>
              </div>
              <div className="flex items-center gap-2 text-sm text-[#667085]">
                <input
                  type="number"
                  min={0}
                  max={60}
                  value={intervalMin}
                  onChange={(event) => setIntervalMin(Number(event.target.value))}
                  className="h-9 w-14 rounded-lg border border-[#e4e7ee] bg-white text-center"
                  aria-label="最短间隔秒数"
                />
                <span>~</span>
                <input
                  type="number"
                  min={0}
                  max={60}
                  value={intervalMax}
                  onChange={(event) => setIntervalMax(Number(event.target.value))}
                  className="h-9 w-14 rounded-lg border border-[#e4e7ee] bg-white text-center"
                  aria-label="最长间隔秒数"
                />
                <span>秒</span>
              </div>
            </div>

            <h3 className="mt-6 text-base font-semibold text-[#1f2430]">转存路径</h3>
            <div className="mt-3 flex items-center gap-3">
              <div className="flex h-12 min-w-0 flex-1 items-center rounded-xl border border-[#e4e7ee] bg-white px-4">
                <input
                  value={usesFileId(account?.provider) ? targetTrail.map((item) => item.name).join(" / ") : targetPath}
                  readOnly={usesFileId(account?.provider)}
                  onChange={(event) => {
                    if (usesFileId(account?.provider)) return;
                    setTargetPath(event.target.value);
                  }}
                  aria-label="转存路径"
                  className="min-w-0 flex-1 bg-transparent text-sm outline-none read-only:cursor-default"
                />
                <button type="button" aria-label="选择文件夹" onClick={() => setPickerOpen(true)} className="text-[#f97316]">
                  <FolderIcon />
                </button>
              </div>
              <button
                type="button"
                disabled={pending || recognized.length === 0}
                onClick={submit}
                className="h-12 shrink-0 rounded-xl bg-gradient-to-r from-[#7c6bff] to-[#b7a8ff] px-5 text-sm font-medium text-white disabled:opacity-50"
              >
                {pending ? "正在创建" : "开始转存"}
              </button>
            </div>
            {dialogError ? <p className="mt-3 text-sm text-danger">{dialogError}</p> : null}
          </div>
        </div>
      ) : null}
      {composer && pickerOpen && accountId !== null ? (
        <FolderPicker
          accountId={accountId}
          initialPath={targetPath}
          initialTrail={usesFileId(account?.provider) ? targetTrail : undefined}
          onCancel={() => setPickerOpen(false)}
          onConfirm={(path, nextTrail) => {
            setTargetPath(path);
            setTargetTrail(nextTrail);
            setPickerOpen(false);
          }}
          onCreated={() => setReloadKey((value) => value + 1)}
        />
      ) : null}
      {riskVerify ? (
        <div
          className="fixed inset-0 z-40 grid place-items-center bg-[#101828]/40 px-4"
          onClick={() => {
            if (!riskSending && !riskChecking) setRiskVerify(null);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="risk-verify-title"
            className="w-full max-w-md rounded-2xl bg-white p-6 border border-line"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="risk-verify-title" className="text-lg font-semibold text-[#1f2430]">
              百度安全验证
            </h2>
            <p className="mt-3 text-sm leading-6 text-[#667085]">
              {riskVerify.detail.message}。验证码将发送到{" "}
              {riskVerify.detail.channels.sms || "已绑定手机号"}。
            </p>
            <div className="mt-4 flex gap-2">
              <input
                value={riskCode}
                onChange={(event) => setRiskCode(event.target.value)}
                placeholder="请输入短信验证码"
                className="h-10 flex-1 rounded-xl border border-line px-3 text-sm outline-none focus:border-[#2f6bff]"
                disabled={riskChecking}
              />
              <button
                type="button"
                disabled={riskSending || riskChecking}
                onClick={() => void sendRiskCode()}
                className="h-10 shrink-0 rounded-xl border border-line px-3 text-sm text-[#344054] disabled:opacity-50"
              >
                {riskSending ? "发送中" : riskSent ? "重新发送" : "发送验证码"}
              </button>
            </div>
            {riskError ? <p className="alert mt-3">{riskError}</p> : null}
            <div className="mt-5 flex justify-end gap-3">
              <button
                type="button"
                disabled={riskSending || riskChecking}
                onClick={() => setRiskVerify(null)}
                className="h-10 rounded-xl px-4 text-sm text-[#667085] disabled:opacity-40"
              >
                取消
              </button>
              <button
                type="button"
                disabled={riskSending || riskChecking || !riskCode.trim()}
                onClick={() => void submitRiskVerify()}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-[#2f6bff] px-4 text-sm font-medium text-white disabled:opacity-50"
              >
                {riskChecking ? <Spinner light /> : null}
                {riskChecking ? "验证中" : "完成验证"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {deleteTarget ? (
        <div
          className="fixed inset-0 z-30 grid place-items-center bg-[#101828]/40 px-4"
          onClick={() => {
            if (busyPath !== deleteTarget.path) setDeleteTarget(null);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-title"
            className="w-full max-w-md rounded-2xl bg-white p-6 border border-line"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="delete-title" className="text-lg font-semibold text-[#1f2430]">
              删除
            </h2>
            <p className="mt-3 text-sm leading-6 text-[#667085]">
              {busyPath === deleteTarget.path ? "正在删除，请稍候" : `确定把「${deleteTarget.name}」移到网盘回收站？`}
            </p>
            <div className="mt-5 flex justify-end gap-3">
              <button
                type="button"
                disabled={busyPath === deleteTarget.path}
                onClick={() => setDeleteTarget(null)}
                className="h-10 rounded-xl px-4 text-sm text-[#667085] disabled:opacity-40"
              >
                取消
              </button>
              <button
                type="button"
                disabled={busyPath !== null}
                onClick={() => void confirmDelete()}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-[#f04438] px-4 text-sm font-medium text-white disabled:opacity-50"
              >
                {busyPath === deleteTarget.path ? <Spinner light /> : null}
                {busyPath === deleteTarget.path ? "正在删除" : "删除"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {batchDeleteOpen ? (
        <div
          className="fixed inset-0 z-30 grid place-items-center bg-[#101828]/40 px-4"
          onClick={() => {
            if (!batchDeletePending) setBatchDeleteOpen(false);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="batch-delete-title"
            className="w-full max-w-md rounded-2xl bg-white p-6 border border-line"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="batch-delete-title" className="text-lg font-semibold text-[#1f2430]">
              删除
            </h2>
            <p className="mt-3 text-sm leading-6 text-[#667085]">
              {batchDeletePending
                ? "正在删除，请稍候"
                : `确定把已选的 ${chosen.length} 项移到网盘回收站？`}
            </p>
            <div className="mt-5 flex justify-end gap-3">
              <button
                type="button"
                disabled={batchDeletePending}
                onClick={() => setBatchDeleteOpen(false)}
                className="h-10 rounded-xl px-4 text-sm text-[#667085] disabled:opacity-40"
              >
                取消
              </button>
              <button
                type="button"
                disabled={batchDeletePending || chosen.length === 0}
                onClick={() => void confirmBatchDelete()}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-[#f04438] px-4 text-sm font-medium text-white disabled:opacity-50"
              >
                {batchDeletePending ? <Spinner light /> : null}
                {batchDeletePending ? "正在删除" : "删除"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {batchRenameOpen && batchPlan ? (
        <div className="fixed inset-0 z-30 grid place-items-center bg-[#101828]/40 px-4" onClick={() => !batchPending && setBatchRenameOpen(false)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="batch-rename-title"
            className="w-full max-w-md rounded-2xl bg-white p-6 border border-line"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="batch-rename-title" className="text-lg font-semibold text-[#1f2430]">
              批量重命名
            </h2>
            <p className="mt-2 text-sm leading-6 text-[#667085]">
              已选 {renameTargets.length} 项，按创建时间从早到晚编号。数字和原名称之间留一个空格。填写 010 时从 010 递增，最多到 999。
            </p>
            <div className="mt-4 flex gap-2">
              {(
                [
                  ["front", "添加到前面"],
                  ["back", "添加到后面"],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  disabled={batchPending}
                  onClick={() => setBatchSide(value)}
                  className={`h-10 flex-1 rounded-xl border text-sm ${batchSide === value ? "border-ink bg-[#f4f6fb] font-medium text-ink" : "border-[#e4e7ee] text-[#667085]"} disabled:opacity-40`}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="mt-4 block text-sm text-[#344054]">
              开始数字
              <input
                value={batchStart}
                onChange={(event) => {
                  setBatchStart(event.target.value);
                  setBatchError("");
                }}
                inputMode="numeric"
                placeholder="010"
                aria-label="开始数字"
                disabled={batchPending}
                className="mt-2 h-11 w-full rounded-xl border border-[#e4e7ee] px-3 font-mono text-sm outline-none disabled:opacity-50"
                onKeyDown={(event) => {
                  if (event.key === "Enter") void submitBatchRename();
                }}
              />
            </label>
            {batchPlan.ok && batchPlan.rows.length > 0 ? (
              <p className="mt-3 break-all text-sm text-[#344054]">
                示例：{batchPlan.rows.slice(0, 2).map((row) => row.name).join("，")}
              </p>
            ) : null}
            {!batchPlan.ok && batchStart.trim() ? <p className="mt-3 text-sm text-danger">{batchPlan.error}</p> : null}
            {batchError ? <p className="mt-3 text-sm text-danger">{batchError}</p> : null}
            <div className="mt-5 flex justify-end gap-3">
              <button type="button" disabled={batchPending} onClick={() => setBatchRenameOpen(false)} className="h-10 rounded-xl px-4 text-sm text-[#667085] disabled:opacity-40">
                取消
              </button>
              <button
                type="button"
                disabled={batchPending || !batchPlan.ok}
                onClick={() => void submitBatchRename()}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-ink px-4 text-sm font-medium text-white disabled:opacity-50"
              >
                {batchPending ? <Spinner light /> : null}
                {batchPending ? "正在重命名" : "开始重命名"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {mkdirOpen ? (
        <div className="fixed inset-0 z-30 grid place-items-center bg-[#101828]/40 px-4" onClick={() => !mkdirPending && setMkdirOpen(false)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="mkdir-title"
            className="w-full max-w-md rounded-2xl bg-white p-6 border border-line"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="mkdir-title" className="text-lg font-semibold text-[#1f2430]">
              新建目录
            </h2>
            <p className="mt-2 text-sm text-[#667085]">将创建在当前打开的目录里。</p>
            <input
              value={mkdirName}
              onChange={(event) => setMkdirName(event.target.value)}
              aria-label="目录名称"
              className="mt-4 h-11 w-full rounded-xl border border-[#e4e7ee] px-3 text-sm outline-none"
              onKeyDown={(event) => {
                if (event.key === "Enter") void confirmMkdir();
              }}
            />
            <div className="mt-5 flex justify-end gap-3">
              <button type="button" disabled={mkdirPending} onClick={() => setMkdirOpen(false)} className="h-10 rounded-xl px-4 text-sm text-[#667085] disabled:opacity-40">
                取消
              </button>
              <button
                type="button"
                disabled={mkdirPending}
                onClick={() => void confirmMkdir()}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-ink px-4 text-sm font-medium text-white disabled:opacity-50"
              >
                {mkdirPending ? <Spinner light /> : null}
                {mkdirPending ? "正在创建" : "创建"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {uploadChooserDest ? (
        <div
          className="fixed inset-0 z-30 grid place-items-center bg-[#101828]/40 px-4"
          onClick={() => setUploadChooserDest(null)}
        >
          <div
            role="dialog"
            className="w-full max-w-xs rounded-2xl bg-white p-4 shadow-xl"
            onClick={(event) => event.stopPropagation()}
          >
            <p className="text-sm font-medium text-ink">上传到此目录</p>
            <p className="mt-1 break-all text-xs text-[#667085]">{uploadChooserDest}</p>
            <div className="mt-4 flex flex-col gap-2">
              <button
                type="button"
                className="h-10 rounded-xl bg-ink text-sm font-medium text-white"
                onClick={() => {
                  const dest = uploadChooserDest;
                  setUploadChooserDest(null);
                  openUploadPicker(dest, "file");
                }}
              >
                上传文件
              </button>
              <button
                type="button"
                className="h-10 rounded-xl border border-[#e4e7ee] text-sm font-medium text-[#344054]"
                onClick={() => {
                  const dest = uploadChooserDest;
                  setUploadChooserDest(null);
                  openUploadPicker(dest, "folder");
                }}
              >
                上传文件夹
              </button>
              <button type="button" className="h-10 text-sm text-[#667085]" onClick={() => setUploadChooserDest(null)}>
                取消
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {downloads.some((task) => task.status === "running") || uploads.some((task) => task.status === "running") ? (
        <div className="fixed bottom-5 right-5 z-30 flex w-80 flex-col gap-3">
          {uploads
            .filter((task) => task.status === "running")
            .map((task) => {
              const percent = task.bytes_total > 0 ? Math.min(100, Math.round((task.bytes_done / task.bytes_total) * 100)) : 0;
              return (
                <div key={`upload-${task.id}`} className="rounded-2xl bg-white px-4 py-3 border border-line">
                  <div className="flex items-start justify-between gap-3">
                    <p className="break-all text-sm font-medium text-[#1f2430]">{uploadLabel(task)}</p>
                    <button type="button" onClick={() => void cancelUpload(task.id)} className="shrink-0 text-sm text-[#f04438]">
                      取消
                    </button>
                  </div>
                  {task.bytes_total > 0 ? (
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#eaecf0]">
                      <div className="h-full rounded-full bg-primary" style={{ width: `${percent}%` }} />
                    </div>
                  ) : null}
                  <p className="mt-2 break-all text-xs text-[#667085]">
                    {formatBytes(task.bytes_done)} / {formatBytes(task.bytes_total)} · {task.files_done}/{task.files_total}
                    {task.current_name ? ` · ${task.current_name}` : ""}
                    <span className="block text-[#98a2b3]">{task.dest_path}</span>
                  </p>
                </div>
              );
            })}
          {downloads
            .filter((task) => task.status === "running")
            .map((task) => {
              const percent = task.bytes_total > 0 ? Math.min(100, Math.round((task.bytes_done / task.bytes_total) * 100)) : 0;
              return (
                <div key={`download-${task.id}`} className="rounded-2xl bg-white px-4 py-3 border border-line">
                  <div className="flex items-start justify-between gap-3">
                    <p className="break-all text-sm font-medium text-[#1f2430]">{downloadLabel(task)}</p>
                    <button type="button" onClick={() => void cancelDownload(task.id)} className="shrink-0 text-sm text-[#f04438]">
                      取消
                    </button>
                  </div>
                  {task.phase === "save" && task.bytes_total > 0 ? (
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#eaecf0]">
                      <div className="h-full rounded-full bg-primary" style={{ width: `${percent}%` }} />
                    </div>
                  ) : null}
                  <p className="mt-2 break-all text-xs text-[#667085]">
                    {task.phase === "list"
                      ? "正在统计大小"
                      : `${formatBytes(task.bytes_done)} / ${formatBytes(task.bytes_total)} · ${task.files_done}/${task.files_total}${task.current_name ? ` · ${task.current_name}` : ""}`}
                  </p>
                </div>
              );
            })}
          {downloads.some((task) => task.status === "running") ? (
            <Link to="/downloads" className="rounded-2xl bg-white px-4 py-2 text-center text-sm text-primary border border-line">
              查看下载记录
            </Link>
          ) : null}
        </div>
      ) : null}
      {shareOpen ? (
        <div className="fixed inset-0 z-30 grid place-items-center bg-[#101828]/40 px-4" onClick={() => !sharePending && setShareOpen(false)}>
          <div
            role="dialog"
            aria-labelledby="share-mode-title"
            className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="share-mode-title" className="text-base font-semibold text-ink">
              分享设置
            </h2>
            <p className="mt-1 text-[13px] text-ink/55">
              {baiduLocked
                ? "百度网盘不支持公开链接，已固定为加密链接。只分享当前这一层勾选的项目。"
                : xunleiQuick
                  ? "迅雷的公开链接是快速分享。提取码由迅雷自动生成，并写在链接里。只分享当前这一层勾选的项目。"
                  : "公开链接无需提取码。加密链接会使用你填写的提取码。只分享当前这一层勾选的项目。"}
            </p>
            <div className="mt-4 space-y-2 text-sm">
              <p className="font-medium text-ink">分享范围</p>
              <label className="flex items-center gap-2">
                <input
                  type="radio"
                  name="share-combine-mode"
                  checked={shareMode === "separate"}
                  onChange={() => setShareMode("separate")}
                />
                逐个分享（每个选项一条链接）
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="radio"
                  name="share-combine-mode"
                  checked={shareMode === "combined"}
                  onChange={() => setShareMode("combined")}
                />
                合并成一个链接
              </label>
            </div>
            <div className="mt-4 space-y-2 text-sm">
              <p className="font-medium text-ink">链接类型</p>
              <label className={`flex items-center gap-2 ${baiduLocked ? "text-ink/40" : ""}`}>
                <input
                  type="radio"
                  name="share-visibility"
                  checked={visibility === "public"}
                  disabled={baiduLocked || xunleiQuick}
                  onChange={() => chooseVisibility("public")}
                />
                公开链接
              </label>
              {xunleiQuick ? null : (
                <label className="flex items-center gap-2">
                  <input
                    type="radio"
                    name="share-visibility"
                    checked={visibility === "private"}
                    disabled={baiduLocked}
                    onChange={() => chooseVisibility("private")}
                  />
                  加密链接
                </label>
              )}
            </div>
            <label className="mt-4 block text-sm">
              <span className="font-medium text-ink">有效期</span>
              <select
                className="mt-2 h-10 w-full rounded-xl border border-line bg-white px-3"
                aria-label="有效期"
                value={period}
                onChange={(event) => setPeriod(Number(event.target.value))}
              >
                <option value={1}>1 天</option>
                <option value={7}>7 天</option>
                <option value={30}>30 天</option>
                <option value={0}>永久</option>
              </select>
            </label>
            {!xunleiQuick && visibility === "private" ? (
              <label className="mt-4 block text-sm">
                <span className="font-medium text-ink">提取码</span>
                <input
                  className="mt-2 h-10 w-full rounded-xl border border-line bg-white px-3"
                  value={shareCode}
                  maxLength={4}
                  placeholder="4 位字母或数字"
                  aria-label="提取码"
                  onChange={(event) => setShareCode(event.target.value)}
                />
              </label>
            ) : null}
            {shareDialogError ? <p className="alert mt-4">{shareDialogError}</p> : null}
            <div className="mt-5 flex justify-end gap-2">
              <button type="button" className="btn btn-secondary" disabled={sharePending} onClick={() => setShareOpen(false)}>
                取消
              </button>
              <button type="button" className="btn btn-primary disabled:opacity-50" disabled={sharePending} onClick={() => void submitBatchShare()}>
                {sharePending ? "正在提交" : "开始分享"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {shareResult ? (
        <div className="fixed inset-0 z-30 grid place-items-center bg-[#101828]/40 px-4" onClick={() => setShareResult(null)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="share-title"
            className="w-full max-w-md rounded-2xl bg-white p-6 border border-line"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 id="share-title" className="text-lg font-semibold text-[#1f2430]">
              分享「{shareResult.name}」
            </h2>
            <p className="mt-4 break-all rounded-xl bg-[#f8f9fc] px-4 py-3 text-sm leading-6 text-[#344054]">
              链接：{shareResult.url}
              {shareResult.password ? (
                <>
                  <br />
                  提取码：{shareResult.password}
                </>
              ) : null}
            </p>
            <div className="mt-5 flex justify-end gap-3">
              <button type="button" onClick={() => setShareResult(null)} className="h-10 rounded-xl px-4 text-sm text-[#667085]">
                关闭
              </button>
              <button
                type="button"
                onClick={() => {
                  const text = shareResult.password ? `链接：${shareResult.url}\n提取码：${shareResult.password}` : `链接：${shareResult.url}`;
                  void navigator.clipboard.writeText(text).then(() => setCopied(true));
                }}
                className="h-10 rounded-xl bg-[#12b76a] px-4 text-sm font-medium text-white"
              >
                {copied ? "已复制" : "复制"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {copyTarget && accountId !== null ? (
        <CopyToPicker
          accountId={accountId}
          sourcePath={copyTarget.path}
          sourceName={copyTarget.name}
          pending={copyPending}
          error={copyError}
          failures={copyFailures}
          onCancel={() => {
            if (copyPending) return;
            setCopyTarget(null);
            setCopyError("");
            setCopyFailures([]);
          }}
          onConfirm={(targets) => void submitCopyTo(targets)}
        />
      ) : null}
      {moveTargets.length > 0 && accountId !== null ? (
        <MoveToPicker
          accountId={accountId}
          mode="move"
          sourcePaths={moveTargets.map((item) => item.path)}
          sourceLabel={moveTargets.length === 1 ? `「${moveTargets[0].name}」` : `已选的 ${moveTargets.length} 项`}
          sourceDir={directory}
          initialTrail={usesFileId(account?.provider) ? trail : undefined}
          pending={movePending}
          error={moveError}
          onCancel={() => {
            if (movePending) return;
            setMoveTargets([]);
            setMoveError("");
          }}
          onConfirm={(dest) => void submitMoveTo(dest)}
          onCreated={() => setReloadKey((value) => value + 1)}
        />
      ) : null}
      {batchCopyTargets.length > 0 && accountId !== null ? (
        <MoveToPicker
          accountId={accountId}
          mode="copy"
          sourcePaths={batchCopyTargets.map((item) => item.path)}
          sourceLabel={batchCopyTargets.length === 1 ? `「${batchCopyTargets[0].name}」` : `已选的 ${batchCopyTargets.length} 项`}
          sourceDir={directory}
          initialTrail={usesFileId(account?.provider) ? trail : undefined}
          pending={batchCopyPending}
          error={batchCopyError}
          failures={batchCopyFailures}
          onCancel={() => {
            if (batchCopyPending) return;
            setBatchCopyTargets([]);
            setBatchCopyError("");
            setBatchCopyFailures([]);
          }}
          onConfirm={(dest) => void submitBatchCopyTo(dest)}
          onCreated={() => setReloadKey((value) => value + 1)}
        />
      ) : null}
      {toast ? (
        <div role="status" className="fixed top-5 left-1/2 z-40 -translate-x-1/2 rounded-full bg-[#12b76a] px-4 py-2 text-sm text-white shadow-lg">
          {toast}
        </div>
      ) : null}
    </div>
  );
}
