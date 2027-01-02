import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import ClearableSelect from "./ClearableSelect";
import TablePager, { PAGE_SIZE, pageOf } from "./TablePager";
import {
  api,
  type LibraryItem,
  type TiebaAccount,
  type WeiboAccount,
  type WeiboAutoPublishConfig,
  type WeiboAutoPublishDispatch,
} from "../api";

type Props = {
  weiboAccounts: WeiboAccount[];
  tiebaAccounts: TiebaAccount[];
  accountsLoading: boolean;
  onError: (message: string) => void;
  onNotice: (message: string) => void;
};

const shanghaiTimeFormatter = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function parseUtcIso(value: string): Date {
  const trimmed = value.trim();
  const hasZone = /(?:[zZ]|[+-]\d{2}:?\d{2})$/.test(trimmed);
  const normalized =
    !hasZone && /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(trimmed)
      ? `${trimmed.replace(" ", "T")}Z`
      : trimmed;
  return new Date(normalized);
}

function formatShanghaiTime(value: string | null) {
  if (!value) return "—";
  const date = parseUtcIso(value);
  if (Number.isNaN(date.getTime())) return value;
  return shanghaiTimeFormatter.format(date);
}

function sameStringSet(a: string[], b: string[]) {
  const sa = new Set(a.map((item) => item.trim()).filter(Boolean));
  const sb = new Set(b.map((item) => item.trim()).filter(Boolean));
  if (sa.size !== sb.size) return false;
  for (const item of sa) {
    if (!sb.has(item)) return false;
  }
  return true;
}

const SCAN_INTERVAL_PRESETS = [15, 30, 60, 120] as const;

const DISPATCH_STATUS_META: Record<string, { label: string; badgeClass: string }> = {
  pending: { label: "待发送", badgeClass: "border-amber-200 bg-amber-50 text-amber-700" },
  running: { label: "派发中", badgeClass: "border-sky-200 bg-sky-50 text-sky-700" },
  sent: { label: "已派发", badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-700" },
  failed: { label: "失败", badgeClass: "border-red-200 bg-red-50 text-danger" },
  cancelled: { label: "已取消", badgeClass: "border-line/80 bg-muted text-ink/55" },
};

function sameNumberSet(a: number[], b: number[]) {
  const sa = new Set(a);
  const sb = new Set(b);
  if (sa.size !== sb.size) return false;
  for (const item of sa) {
    if (!sb.has(item)) return false;
  }
  return true;
}

export default function WeiboAutoPublishPanel({
  weiboAccounts,
  tiebaAccounts,
  accountsLoading,
  onError,
  onNotice,
}: Props) {
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [loadErrorMessage, setLoadErrorMessage] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [cancellingIds, setCancellingIds] = useState<Set<number>>(() => new Set());

  const [savedConfig, setSavedConfig] = useState<WeiboAutoPublishConfig | null>(null);
  const [dispatches, setDispatches] = useState<WeiboAutoPublishDispatch[]>([]);
  const [dispatchPage, setDispatchPage] = useState(1);
  const [dispatchPageSize, setDispatchPageSize] = useState(PAGE_SIZE);

  // Form state synced with savedConfig
  const [enabled, setEnabled] = useState(false);
  const [accountMode, setAccountMode] = useState<"all" | "selected">("all");
  const [selectedWeiboIds, setSelectedWeiboIds] = useState<number[]>([]);
  const [autoComment, setAutoComment] = useState(true);
  const [autoTieba, setAutoTieba] = useState(false);
  const [tiebaAccountId, setTiebaAccountId] = useState<number | null>(null);
  const [tiebaForum, setTiebaForum] = useState("");
  const [scanIntervalMinutes, setScanIntervalMinutes] = useState(30);
  const [blacklistPrefixes, setBlacklistPrefixes] = useState<string[]>([]);
  const [blacklistDraft, setBlacklistDraft] = useState("");
  const [libraryItems, setLibraryItems] = useState<LibraryItem[]>([]);

  const [tiebaForums, setTiebaForums] = useState<{ name: string; fid: string }[]>([]);
  const [tiebaForumsLoading, setTiebaForumsLoading] = useState(false);

  const mountedRef = useRef(true);
  const stateSeqRef = useRef(0);
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const validWeiboAccounts = useMemo(
    () => weiboAccounts.filter((row) => row.status === "valid"),
    [weiboAccounts],
  );
  const validTiebaAccounts = useMemo(
    () => tiebaAccounts.filter((row) => row.status === "valid"),
    [tiebaAccounts],
  );

  const applyConfigToForm = useCallback((cfg: WeiboAutoPublishConfig) => {
    setEnabled(cfg.enabled);
    setAccountMode(cfg.account_mode);
    setSelectedWeiboIds(cfg.weibo_account_ids);
    setAutoComment(cfg.auto_comment);
    setAutoTieba(cfg.auto_tieba);
    setTiebaAccountId(cfg.tieba_account_id);
    setTiebaForum(cfg.tieba_forum || "");
    setScanIntervalMinutes(cfg.scan_interval_minutes || 30);
    setBlacklistPrefixes(cfg.blacklist_prefixes || []);
  }, []);

  const loadState = useCallback(
    async (syncForm: boolean) => {
      const seq = ++stateSeqRef.current;
      const state = await api.weiboAutoPublishState();
      if (!mountedRef.current || seq !== stateSeqRef.current) return;
      setSavedConfig(state.config);
      setDispatches(state.dispatches);
      setLoadFailed(false);
      setLoadErrorMessage("");
      if (syncForm) {
        applyConfigToForm(state.config);
      }
    },
    [applyConfigToForm],
  );

  const runInitialLoad = useCallback(async () => {
    setLoading(true);
    setLoadFailed(false);
    setLoadErrorMessage("");
    onErrorRef.current("");
    try {
      await loadState(true);
    } catch (caught: unknown) {
      if (!mountedRef.current) return;
      const msg = caught instanceof Error ? caught.message : "加载定时自动发布配置失败";
      setLoadFailed(true);
      setLoadErrorMessage(msg);
      onErrorRef.current(msg);
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [loadState]);

  useEffect(() => {
    void runInitialLoad();
    api
      .library()
      .then((rows) => {
        if (mountedRef.current) setLibraryItems(rows);
      })
      .catch(() => undefined);
  }, [runInitialLoad]);

  // Keep a valid default Tieba account selected once accounts & config have loaded
  useEffect(() => {
    if (accountsLoading || savedConfig === null || !autoTieba) return;
    if (
      tiebaAccountId != null &&
      validTiebaAccounts.some((account) => account.id === tiebaAccountId)
    ) {
      return;
    }
    const fallbackId = validTiebaAccounts[0]?.id ?? null;
    if (fallbackId !== tiebaAccountId) {
      setTiebaAccountId(fallbackId);
      setTiebaForum("");
    }
  }, [accountsLoading, savedConfig, autoTieba, tiebaAccountId, validTiebaAccounts]);

  // Load Tieba forums when autoTieba + tiebaAccountId are active
  useEffect(() => {
    if (!autoTieba || tiebaAccountId == null) {
      setTiebaForums([]);
      setTiebaForumsLoading(false);
      return;
    }
    let cancelled = false;
    setTiebaForumsLoading(true);
    setTiebaForums([]);
    api
      .tiebaAccountForums(tiebaAccountId)
      .then((result) => {
        if (cancelled || !mountedRef.current) return;
        const forums = result.forums || [];
        setTiebaForums(forums);
        setTiebaForum((current) => {
          if (current && forums.some((forum) => forum.name === current)) {
            return current;
          }
          return forums[0]?.name || "";
        });
      })
      .catch((caught: unknown) => {
        if (cancelled || !mountedRef.current) return;
        setTiebaForums([]);
        setTiebaForum("");
        onErrorRef.current(caught instanceof Error ? caught.message : "读取关注贴吧失败");
      })
      .finally(() => {
        if (!cancelled && mountedRef.current) setTiebaForumsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [autoTieba, tiebaAccountId]);

  const selectedValidWeiboIds = useMemo(() => {
    const validSet = new Set(validWeiboAccounts.map((row) => row.id));
    return selectedWeiboIds.filter((id) => validSet.has(id));
  }, [selectedWeiboIds, validWeiboAccounts]);

  const selectedExpiredWeiboAccounts = useMemo(
    () =>
      weiboAccounts.filter(
        (row) => row.status !== "valid" && selectedWeiboIds.includes(row.id),
      ),
    [weiboAccounts, selectedWeiboIds],
  );

  const hasUnsavedChanges = useMemo(() => {
    if (!savedConfig) return false;
    if (enabled !== savedConfig.enabled) return true;
    if (accountMode !== savedConfig.account_mode) return true;
    if (
      accountMode === "selected" &&
      !sameNumberSet(selectedValidWeiboIds, savedConfig.weibo_account_ids)
    ) {
      return true;
    }
    if (autoComment !== savedConfig.auto_comment) return true;
    if (autoTieba !== savedConfig.auto_tieba) return true;
    if (scanIntervalMinutes !== savedConfig.scan_interval_minutes) return true;
    if (!sameStringSet(blacklistPrefixes, savedConfig.blacklist_prefixes || [])) {
      return true;
    }
    if (autoTieba) {
      if ((tiebaAccountId ?? null) !== (savedConfig.tieba_account_id ?? null)) return true;
      if (tiebaForum.trim() !== (savedConfig.tieba_forum || "").trim()) return true;
    }
    return false;
  }, [
    savedConfig,
    enabled,
    accountMode,
    selectedValidWeiboIds,
    autoComment,
    autoTieba,
    scanIntervalMinutes,
    blacklistPrefixes,
    tiebaAccountId,
    tiebaForum,
  ]);

  function toggleWeiboAccount(id: number) {
    setSelectedWeiboIds((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  }

  function toggleAllWeiboAccounts() {
    if (selectedValidWeiboIds.length === validWeiboAccounts.length) {
      setSelectedWeiboIds([]);
    } else {
      setSelectedWeiboIds(validWeiboAccounts.map((row) => row.id));
    }
  }

  const libraryNameByPrefix = useMemo(() => {
    const exact = new Map<string, string>();
    const byNum = new Map<number, string>();
    for (const item of libraryItems) {
      const prefix = (item.prefix || "").trim();
      const name = (item.name || "").split("#", 1)[0].trim();
      if (!prefix || !name) continue;
      exact.set(prefix, name);
      if (/^\d+$/.test(prefix)) {
        byNum.set(Number.parseInt(prefix, 10), name);
      }
    }
    return { exact, byNum };
  }, [libraryItems]);

  function prefixKey(raw: string): string {
    const cleaned = raw.trim();
    if (/^\d+$/.test(cleaned)) {
      return `n:${Number.parseInt(cleaned, 10)}`;
    }
    return `s:${cleaned}`;
  }

  function addBlacklistPrefix(raw: string) {
    const cleaned = raw.trim();
    if (!cleaned) return;
    if (cleaned.length > 16) {
      onError("黑名单编号长度不能超过 16 位");
      return;
    }
    setBlacklistPrefixes((current) => {
      const key = prefixKey(cleaned);
      if (current.some((item) => prefixKey(item) === key)) {
        return current;
      }
      return [...current, cleaned];
    });
    setBlacklistDraft("");
  }

  function removeBlacklistPrefix(target: string) {
    const key = prefixKey(target);
    setBlacklistPrefixes((current) => current.filter((item) => prefixKey(item) !== key));
  }

  const blacklistSelectOptions = useMemo(() => {
    const activeKeys = new Set(blacklistPrefixes.map(prefixKey));
    return libraryItems
      .filter((item) => !activeKeys.has(prefixKey(item.prefix)))
      .map((item) => {
        const name = (item.name || "").split("#", 1)[0].trim();
        return {
          value: item.prefix,
          label: name ? `${item.prefix} · ${name}` : item.prefix,
        };
      });
  }, [libraryItems, blacklistPrefixes]);

  function labelForBlacklistedPrefix(prefix: string) {
    const cleaned = prefix.trim();
    const byExact = libraryNameByPrefix.exact.get(cleaned);
    if (byExact) return `${cleaned} · ${byExact}`;
    if (/^\d+$/.test(cleaned)) {
      const byNum = libraryNameByPrefix.byNum.get(Number.parseInt(cleaned, 10));
      if (byNum) return `${cleaned} · ${byNum}`;
    }
    return cleaned;
  }

  function handleSelectTiebaAccount(accountId: number) {
    if (accountId === tiebaAccountId) return;
    setTiebaAccountId(accountId);
    setTiebaForum("");
  }

  async function handleSave() {
    if (savedConfig === null) return;
    onError("");
    onNotice("");
    if (enabled && accountMode === "selected" && selectedValidWeiboIds.length === 0 && !autoTieba) {
      onError("请至少选择一个有效微博账号，或开启贴吧发布");
      return;
    }
    if (autoTieba && tiebaAccountId == null) {
      onError("已开启同时发布到贴吧，请先绑定有效的贴吧账号");
      return;
    }
    if (autoTieba && (tiebaForumsLoading || !tiebaForum.trim())) {
      onError(tiebaForumsLoading ? "正在加载关注贴吧，请稍候再保存" : "请选择目标贴吧后再保存");
      return;
    }
    if (
      !Number.isInteger(scanIntervalMinutes) ||
      scanIntervalMinutes < 5 ||
      scanIntervalMinutes > 1440
    ) {
      onError("扫描间隔需在 5 到 1440 分钟之间");
      return;
    }

    setSaving(true);
    const seq = ++stateSeqRef.current;
    try {
      const state = await api.saveWeiboAutoPublish({
        enabled,
        account_mode: accountMode,
        weibo_account_ids: selectedValidWeiboIds,
        auto_comment: autoComment,
        auto_tieba: autoTieba,
        tieba_account_id: autoTieba ? tiebaAccountId : null,
        tieba_forum: autoTieba ? tiebaForum.trim() : "",
        scan_interval_minutes: scanIntervalMinutes,
        blacklist_prefixes: blacklistPrefixes,
      });
      if (!mountedRef.current || seq !== stateSeqRef.current) return;
      setSavedConfig(state.config);
      setDispatches(state.dispatches);
      applyConfigToForm(state.config);
      onNotice(state.config.enabled ? "定时自动发布配置已保存并启用" : "定时自动发布配置已保存（已关闭）");
    } catch (caught) {
      if (!mountedRef.current) return;
      onError(caught instanceof Error ? caught.message : "保存定时自动发布配置失败");
    } finally {
      if (mountedRef.current) setSaving(false);
    }
  }

  async function handleScan() {
    if (!savedConfig?.enabled) {
      onError("请先开启总开关并保存配置后再执行扫描");
      return;
    }
    onError("");
    onNotice("");
    setScanning(true);
    const seq = ++stateSeqRef.current;
    try {
      const res = await api.scanWeiboAutoPublish();
      if (!mountedRef.current || seq !== stateSeqRef.current) return;
      setSavedConfig(res.config);
      setDispatches(res.dispatches);
      if (res.enqueued > 0) {
        setDispatchPage(1);
      }
      if (res.error) {
        onError(res.error);
      } else {
        const skippedParts = [
          `跳过无配图 ${res.skipped_no_images} 部`,
          `已发送 ${res.skipped_dedup} 部`,
        ];
        if (res.skipped_blacklisted > 0) {
          skippedParts.push(`黑名单跳过 ${res.skipped_blacklisted} 部`);
        }
        if (res.skipped_invalid > 0) {
          skippedParts.push(`无效条目 ${res.skipped_invalid} 部`);
        }
        onNotice(
          `扫描完成：今日更新 ${res.scanned_today} 部，本次入队 ${res.enqueued} 部（${skippedParts.join(" / ")}）`,
        );
      }
    } catch (caught) {
      if (!mountedRef.current) return;
      onError(caught instanceof Error ? caught.message : "扫描今日更新失败");
    } finally {
      if (mountedRef.current) setScanning(false);
    }
  }

  async function handleRefresh() {
    onError("");
    setRefreshing(true);
    try {
      await loadState(savedConfig === null);
    } catch (caught) {
      if (!mountedRef.current) return;
      onError(caught instanceof Error ? caught.message : "刷新调度队列失败");
    } finally {
      if (mountedRef.current) setRefreshing(false);
    }
  }

  async function handleCancelDispatch(row: WeiboAutoPublishDispatch) {
    onError("");
    setCancellingIds((prev) => new Set(prev).add(row.id));
    ++stateSeqRef.current;
    try {
      const updated = await api.cancelWeiboAutoPublishDispatch(row.id);
      if (!mountedRef.current) return;
      setDispatches((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      onNotice(`已取消「${row.title_snapshot}」的待发送任务`);
    } catch (caught) {
      if (!mountedRef.current) return;
      onError(caught instanceof Error ? caught.message : "取消待发送任务失败");
    } finally {
      if (mountedRef.current) {
        setCancellingIds((prev) => {
          const next = new Set(prev);
          next.delete(row.id);
          return next;
        });
      }
    }
  }

  const scanDisabled =
    loading || saving || scanning || !savedConfig?.enabled || hasUnsavedChanges;

  const pagedDispatches = useMemo(
    () => pageOf(dispatches, dispatchPage, dispatchPageSize),
    [dispatches, dispatchPage, dispatchPageSize],
  );

  return (
    <div className="space-y-4" role="tabpanel">
      {/* 配置卡片 */}
      <section className="rounded-2xl border border-line bg-white p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-ink">定时自动发布配置</h2>
            <p className="mt-1 text-xs leading-5 text-ink/60">
              每 {scanIntervalMinutes} 分钟检查资源库今日更新（跨过凌晨首次自动检查昨日更新）；有多个资源时首个立即发送、其余间隔{" "}
              {savedConfig?.post_interval_minutes ?? 10} 分钟发送；黑名单或无对应编号配图目录自动跳过；同日同集数不重复发。
            </p>
            <p className="mt-1 text-xs text-ink/55">
              配图目录与文案提示词请在
              <Link
                to="/settings?tab=manju"
                className="mx-1 font-medium text-primary-dark hover:underline"
              >
                系统配置 · 漫剧发布配置
              </Link>
              中管理。
            </p>
          </div>
          {savedConfig?.last_scanned_at ? (
            <span className="shrink-0 rounded-full bg-muted px-3 py-1 text-xs tabular-nums text-ink/70">
              上次扫描：{formatShanghaiTime(savedConfig.last_scanned_at)}
            </span>
          ) : null}
        </div>

        {loading ? (
          <p className="mt-4 text-sm text-ink/50">正在加载配置…</p>
        ) : loadFailed || savedConfig === null ? (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50/70 px-4 py-3.5">
            <div className="text-sm text-danger">
              {loadErrorMessage || "加载定时自动发布配置失败，请重试"}
            </div>
            <button
              type="button"
              className="btn btn-secondary !h-9 !px-3.5 !text-xs"
              onClick={() => void runInitialLoad()}
            >
              重新加载
            </button>
          </div>
        ) : (
          <div className="mt-4 space-y-5">
            {/* 总开关 */}
            <div
              className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4 transition ${
                enabled ? "border-primary bg-[#f0fdfa]/50" : "border-line/80 bg-[#fafbfc]"
              }`}
            >
              <div>
                <p className="text-sm font-semibold text-ink">自动发布总开关</p>
                <p className="mt-0.5 text-xs text-ink/55">
                  {enabled
                    ? `已开启：将每 ${scanIntervalMinutes} 分钟自动扫描并按间隔队列发布`
                    : "已关闭：不会自动扫描或派发任务"}
                </p>
              </div>
              <label className="inline-flex cursor-pointer items-center gap-2 text-sm font-medium text-ink">
                <input
                  type="checkbox"
                  className="h-4 w-4 rounded border-line accent-primary"
                  checked={enabled}
                  onChange={(event) => setEnabled(event.target.checked)}
                />
                <span>{enabled ? "已开启" : "开启自动发布"}</span>
              </label>
            </div>

            {/* 扫描频率 */}
            <div className="space-y-2.5 rounded-xl border border-line/80 bg-[#fafbfc] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-sm font-semibold text-ink">资源库扫描间隔</p>
                  <p className="mt-0.5 text-xs text-ink/55">
                    设置后台检查「今日更新」资源的频率（5～1440 分钟，多条资源发送固定间隔{" "}
                    {savedConfig.post_interval_minutes} 分钟）
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {SCAN_INTERVAL_PRESETS.map((minutes) => {
                  const active = scanIntervalMinutes === minutes;
                  return (
                    <button
                      key={`scan-preset-${minutes}`}
                      type="button"
                      onClick={() => setScanIntervalMinutes(minutes)}
                      className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                        active
                          ? "bg-primary text-white"
                          : "border border-line bg-white text-ink/70 hover:border-primary/60"
                      }`}
                    >
                      {minutes} 分钟
                    </button>
                  );
                })}
                <label className="ml-1 inline-flex items-center gap-1.5 text-xs text-ink/70">
                  <span>自定义</span>
                  <input
                    type="number"
                    aria-label="扫描间隔分钟数"
                    min={5}
                    max={1440}
                    step={1}
                    value={Number.isFinite(scanIntervalMinutes) ? scanIntervalMinutes : ""}
                    onChange={(event) => {
                      const next = Number.parseInt(event.target.value, 10);
                      setScanIntervalMinutes(Number.isFinite(next) ? next : 0);
                    }}
                    className="h-8 w-20 rounded-lg border border-line bg-white px-2 text-center text-xs tabular-nums text-ink outline-none focus:border-primary"
                  />
                  <span>分钟</span>
                </label>
              </div>
            </div>

            {/* 微博发布账号模式 */}
            <div className="space-y-3 rounded-xl border border-line/80 bg-[#fafbfc] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-semibold text-ink">微博发布账号模式</span>
                {accountMode === "selected" && validWeiboAccounts.length > 0 ? (
                  <button
                    type="button"
                    onClick={toggleAllWeiboAccounts}
                    className="text-xs font-medium text-primary hover:underline"
                  >
                    {selectedValidWeiboIds.length === validWeiboAccounts.length ? "清空" : "全选"}
                  </button>
                ) : null}
              </div>

              <div className="grid gap-2.5 sm:grid-cols-2">
                <label
                  className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-sm transition ${
                    accountMode === "all"
                      ? "border-primary bg-white"
                      : "border-line/70 bg-white/60 hover:border-primary/50"
                  }`}
                >
                  <input
                    type="radio"
                    name="weibo-auto-account-mode"
                    className="mt-0.5 h-4 w-4 accent-primary"
                    checked={accountMode === "all"}
                    onChange={() => setAccountMode("all")}
                  />
                  <span>
                    <span className="block font-medium text-ink">全部有效微博账号（含后续新绑定账号）</span>
                    <span className="mt-0.5 block text-xs text-ink/50">
                      当前有效微博账号：{validWeiboAccounts.length} 个
                    </span>
                  </span>
                </label>

                <label
                  className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-sm transition ${
                    accountMode === "selected"
                      ? "border-primary bg-white"
                      : "border-line/70 bg-white/60 hover:border-primary/50"
                  }`}
                >
                  <input
                    type="radio"
                    name="weibo-auto-account-mode"
                    className="mt-0.5 h-4 w-4 accent-primary"
                    checked={accountMode === "selected"}
                    onChange={() => setAccountMode("selected")}
                  />
                  <span>
                    <span className="block font-medium text-ink">指定微博账号</span>
                    <span className="mt-0.5 block text-xs text-ink/50">
                      仅发送到下方选中的微博账号
                    </span>
                  </span>
                </label>
              </div>

              {accountMode === "selected" ? (
                <div className="space-y-2 pt-1">
                  <div className="flex flex-wrap gap-1.5">
                    {validWeiboAccounts.map((account) => {
                      const active = selectedValidWeiboIds.includes(account.id);
                      return (
                        <button
                          key={`auto-wb-${account.id}`}
                          type="button"
                          onClick={() => toggleWeiboAccount(account.id)}
                          className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                            active
                              ? "bg-primary text-white"
                              : "border border-line bg-white text-ink/70 hover:border-primary/60"
                          }`}
                        >
                          {account.screen_name}
                        </button>
                      );
                    })}
                    {validWeiboAccounts.length === 0 ? (
                      <p className="text-xs text-ink/45">暂无可用微博账号，请先在左侧绑定</p>
                    ) : null}
                  </div>
                  {selectedExpiredWeiboAccounts.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-1.5 text-xs text-amber-700">
                      <span>已选失效账号（重扫恢复前不会派发）：</span>
                      {selectedExpiredWeiboAccounts.map((account) => (
                        <span
                          key={`auto-wb-expired-${account.id}`}
                          className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800"
                        >
                          <span>{account.screen_name}</span>
                          <span className="rounded bg-amber-200/70 px-1 text-[10px]">已过期</span>
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>

            {/* 漫剧黑名单 */}
            <div className="space-y-3 rounded-xl border border-line/80 bg-[#fafbfc] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-sm font-semibold text-ink">
                    漫剧黑名单
                    {blacklistPrefixes.length > 0 ? (
                      <span className="ml-2 rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-ink/70">
                        {blacklistPrefixes.length} 部
                      </span>
                    ) : null}
                  </p>
                  <p className="mt-0.5 text-xs text-ink/55">
                    加入黑名单的漫剧会在自动扫描与派发时跳过，不会创建或发送任务（保存后也会自动取消队列中同编号待发项）
                  </p>
                </div>
                {blacklistPrefixes.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => setBlacklistPrefixes([])}
                    className="text-xs font-medium text-ink/55 hover:text-danger"
                  >
                    清空黑名单
                  </button>
                ) : null}
              </div>

              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <ClearableSelect
                  className="min-w-0 flex-1"
                  options={blacklistSelectOptions}
                  value={null}
                  onChange={(next) => {
                    if (next) addBlacklistPrefix(next);
                  }}
                  placeholder={
                    libraryItems.length === 0
                      ? "资源库暂无剧目（可右侧直接输入编号）"
                      : "从资源库搜索剧名或编号加入黑名单…"
                  }
                  ariaLabel="选择加入黑名单的漫剧"
                  searchable
                  searchPlaceholder="搜索编号或剧名"
                  triggerClassName="flex h-9 w-full cursor-pointer items-center gap-2 rounded-lg border bg-white px-3 text-xs"
                />
                <div className="flex items-center gap-1.5">
                  <input
                    type="text"
                    aria-label="手动输入黑名单编号"
                    placeholder="或输入编号如 009"
                    value={blacklistDraft}
                    onChange={(event) => setBlacklistDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        addBlacklistPrefix(blacklistDraft);
                      }
                    }}
                    className="h-9 w-36 rounded-lg border border-line bg-white px-2.5 text-xs text-ink outline-none focus:border-primary"
                  />
                  <button
                    type="button"
                    className="btn btn-secondary !h-9 !rounded-lg !px-3 !text-xs !font-medium"
                    disabled={!blacklistDraft.trim()}
                    onClick={() => addBlacklistPrefix(blacklistDraft)}
                  >
                    添加
                  </button>
                </div>
              </div>

              {blacklistPrefixes.length > 0 ? (
                <div className="flex flex-wrap gap-1.5">
                  {blacklistPrefixes.map((prefix) => (
                    <span
                      key={`bl-${prefix}`}
                      className="inline-flex items-center gap-1.5 rounded-full border border-line bg-white px-3 py-1 text-xs font-medium text-ink"
                    >
                      <span>{labelForBlacklistedPrefix(prefix)}</span>
                      <button
                        type="button"
                        aria-label={`移除黑名单 ${prefix}`}
                        onClick={() => removeBlacklistPrefix(prefix)}
                        className="grid h-4 w-4 place-items-center rounded-full bg-muted text-[11px] text-ink/60 transition hover:bg-danger hover:text-white"
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-ink/45">当前黑名单为空，所有今日更新剧目均会正常参与自动发布</p>
              )}
            </div>

            {/* 发布选项 */}
            <div className="space-y-3 rounded-xl border border-line/80 bg-[#fafbfc] p-4">
              <p className="text-sm font-semibold text-ink">发布选项</p>

              <label className="flex cursor-pointer items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  className="h-4 w-4 rounded border-line accent-primary"
                  checked={autoComment}
                  onChange={(event) => setAutoComment(event.target.checked)}
                />
                <span>自动评论资源库网盘链接（渡 / 跨 / 汛）</span>
              </label>

              <div className="space-y-2.5 border-t border-line/60 pt-3">
                <label className="flex cursor-pointer items-center gap-2 text-sm text-ink">
                  <input
                    type="checkbox"
                    className="h-4 w-4 rounded border-line accent-primary"
                    checked={autoTieba}
                    onChange={(event) => setAutoTieba(event.target.checked)}
                  />
                  <span>同时发布到贴吧</span>
                </label>

                {autoTieba ? (
                  <div className="space-y-2.5 rounded-xl border border-line bg-white p-3.5">
                    <div className="flex flex-wrap gap-1.5">
                      {validTiebaAccounts.map((account) => {
                        const active = tiebaAccountId === account.id;
                        return (
                          <button
                            key={`auto-tb-${account.id}`}
                            type="button"
                            onClick={() => handleSelectTiebaAccount(account.id)}
                            className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                              active
                                ? "bg-primary text-white"
                                : "border border-line bg-white text-ink/70 hover:border-primary/60"
                            }`}
                          >
                            {account.screen_name || account.tieba_uid}
                          </button>
                        );
                      })}
                      {validTiebaAccounts.length === 0 ? (
                        <p className="text-xs text-ink/45">暂无可用贴吧账号，请先在左侧绑定</p>
                      ) : null}
                    </div>

                    {validTiebaAccounts.length > 0 ? (
                      <select
                        aria-label="定时发布目标贴吧"
                        className="h-9 w-full rounded-lg border border-line bg-white px-2.5 text-xs text-ink outline-none focus:border-primary"
                        value={tiebaForum}
                        disabled={tiebaForumsLoading || tiebaForums.length === 0}
                        onChange={(event) => setTiebaForum(event.target.value)}
                      >
                        {tiebaForumsLoading ? (
                          <option value="">正在加载关注贴吧…</option>
                        ) : tiebaForums.length === 0 ? (
                          <option value="">该账号暂无关注贴吧</option>
                        ) : (
                          tiebaForums.map((forum) => (
                            <option key={`${forum.fid}-${forum.name}`} value={forum.name}>
                              {forum.name}
                            </option>
                          ))
                        )}
                      </select>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </div>

            {/* 操作按钮 */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line/60 pt-4">
              <div className="text-xs text-ink/55">
                {!savedConfig.enabled
                  ? "请先开启自动发布开关并点击「保存配置」后再扫描"
                  : hasUnsavedChanges
                    ? "当前配置有未保存修改，请先保存后再扫描"
                    : "配置已生效，可手动触发一次今日更新扫描"}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  className="btn btn-secondary !h-10"
                  disabled={scanDisabled}
                  onClick={() => void handleScan()}
                >
                  {scanning ? "扫描中…" : "立即扫描一次"}
                </button>
                <button
                  type="button"
                  className="btn btn-primary !h-10"
                  disabled={saving}
                  onClick={() => void handleSave()}
                >
                  {saving ? "保存中…" : "保存配置"}
                </button>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* 调度队列与历史 */}
      <section className="rounded-2xl border border-line bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-ink">调度队列与发送记录</h2>
            <span className="rounded-full bg-muted px-2.5 py-0.5 text-xs font-medium text-ink/70">
              共 {dispatches.length} 条
            </span>
          </div>
          <button
            type="button"
            className="btn btn-secondary !h-8 !rounded-lg !px-3 !text-xs !font-medium"
            disabled={loading || refreshing || saving || scanning}
            onClick={() => void handleRefresh()}
          >
            {refreshing ? "刷新中…" : "刷新"}
          </button>
        </div>

        {loading ? (
          <p className="mt-4 text-sm text-ink/50">正在加载调度记录…</p>
        ) : loadFailed || savedConfig === null ? (
          <p className="mt-4 text-sm text-ink/50">配置加载失败，请先重新加载</p>
        ) : dispatches.length === 0 ? (
          <p className="mt-4 rounded-xl border border-dashed border-line px-4 py-8 text-center text-sm text-ink/45">
            暂无定时调度记录，开启自动发布并扫描后将在此展示待发队列与历史状态
          </p>
        ) : (
          <div className="mt-4 overflow-hidden rounded-xl border border-line/80">
            <div className="divide-y divide-line/60 md:hidden">
              {pagedDispatches.rows.map((row) => {
                const meta = DISPATCH_STATUS_META[row.status] ?? {
                  label: row.status,
                  badgeClass: "border-line bg-muted text-ink/70",
                };
                const isCancelling = cancellingIds.has(row.id);
                return (
                  <article key={row.id} className="space-y-2 px-4 py-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-md bg-muted px-2 py-0.5 text-xs font-semibold text-ink">
                        {row.prefix}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">
                        {row.title_snapshot}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-xs font-medium ${meta.badgeClass}`}
                      >
                        {meta.label}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink/55">
                      <span className="tabular-nums">
                        计划时间：{formatShanghaiTime(row.scheduled_at)}
                      </span>
                      <div className="flex items-center gap-2">
                        {row.status === "pending" ? (
                          <button
                            type="button"
                            className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                            disabled={isCancelling}
                            onClick={() => void handleCancelDispatch(row)}
                          >
                            {isCancelling ? "取消中…" : "取消"}
                          </button>
                        ) : null}
                        {row.job_id != null ? (
                          <Link
                            to={`/jobs/${row.job_id}`}
                            className="inline-flex h-7 items-center rounded-lg border border-line bg-white px-2.5 text-xs font-medium text-primary-dark transition hover:border-primary"
                          >
                            查看任务
                          </Link>
                        ) : null}
                      </div>
                    </div>
                    {row.error ? (
                      <p className="text-xs text-danger">{row.error}</p>
                    ) : null}
                  </article>
                );
              })}
            </div>

            <div className="hidden overflow-x-auto md:block">
              <table className="w-full border-collapse text-left text-sm">
                <thead className="bg-canvas text-[12px] text-ink/50">
                  <tr>
                    <th className="px-4 py-3 font-medium">编号</th>
                    <th className="px-4 py-3 font-medium">漫剧标题</th>
                    <th className="px-4 py-3 font-medium">状态</th>
                    <th className="px-4 py-3 font-medium">计划时间</th>
                    <th className="px-4 py-3 font-medium">说明</th>
                    <th className="px-4 py-3 font-medium text-right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {pagedDispatches.rows.map((row) => {
                    const meta = DISPATCH_STATUS_META[row.status] ?? {
                      label: row.status,
                      badgeClass: "border-line bg-muted text-ink/70",
                    };
                    const isCancelling = cancellingIds.has(row.id);
                    return (
                      <tr key={row.id} className="border-t border-line hover:bg-canvas">
                        <td className="whitespace-nowrap px-4 py-3">
                          <span className="rounded-md bg-muted px-2 py-0.5 text-xs font-semibold text-ink">
                            {row.prefix}
                          </span>
                        </td>
                        <td className="max-w-xs truncate px-4 py-3 font-medium text-ink">
                          {row.title_snapshot}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3">
                          <span
                            className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badgeClass}`}
                          >
                            {meta.label}
                          </span>
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-xs tabular-nums text-ink/70">
                          {formatShanghaiTime(row.scheduled_at)}
                        </td>
                        <td className="max-w-xs truncate px-4 py-3 text-xs text-danger">
                          {row.error || <span className="text-ink/35">—</span>}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-right">
                          <div className="inline-flex items-center gap-2">
                            {row.status === "pending" ? (
                              <button
                                type="button"
                                className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                                disabled={isCancelling}
                                onClick={() => void handleCancelDispatch(row)}
                              >
                                {isCancelling ? "取消中…" : "取消"}
                              </button>
                            ) : null}
                            {row.job_id != null ? (
                              <Link
                                to={`/jobs/${row.job_id}`}
                                className="inline-flex h-7 items-center rounded-lg border border-line bg-white px-2.5 text-xs font-medium text-primary-dark transition hover:border-primary"
                              >
                                查看任务
                              </Link>
                            ) : null}
                            {row.status !== "pending" && row.job_id == null ? (
                              <span className="text-xs text-ink/35">—</span>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <TablePager
              page={pagedDispatches.page}
              total={dispatches.length}
              pageSize={dispatchPageSize}
              onPage={setDispatchPage}
              onPageSize={(size) => {
                setDispatchPageSize(size);
                setDispatchPage(1);
              }}
            />
          </div>
        )}
      </section>
    </div>
  );
}
