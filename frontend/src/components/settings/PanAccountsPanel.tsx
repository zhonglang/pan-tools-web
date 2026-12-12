import { useEffect, useMemo, useRef, useState } from "react";
import { api, type PanAccount } from "../../api";

export type PanProvider = "baidu" | "quark" | "xunlei";

export const PAN_PROVIDERS: PanProvider[] = ["baidu", "quark", "xunlei"];

export const PROVIDER_META: Record<
  PanProvider,
  {
    name: string;
    short: string;
    appName: string;
    badgeBg: string;
    badgeText: string;
    ring: string;
    dot: string;
    accentBorder: string;
    scanGuide: string;
  }
> = {
  baidu: {
    name: "百度网盘",
    short: "百度",
    appName: "百度网盘 App",
    badgeBg: "bg-[#eff6ff]",
    badgeText: "text-[#1d4ed8]",
    ring: "ring-[#bfdbfe]",
    dot: "bg-[#2563eb]",
    accentBorder: "hover:border-[#93c5fd]",
    scanGuide: "打开百度网盘 App 首页右上角「扫一扫」；若提示不支持在网盘内访问，返回首页重新使用右上角扫一扫。",
  },
  quark: {
    name: "夸克网盘",
    short: "夸克",
    appName: "夸克 App",
    badgeBg: "bg-[#eef2ff]",
    badgeText: "text-[#4338ca]",
    ring: "ring-[#c7d2fe]",
    dot: "bg-[#4f46e5]",
    accentBorder: "hover:border-[#a5b4fc]",
    scanGuide: "打开夸克 App 扫一扫，手机端确认授权后返回此弹窗点击「确认绑定」。",
  },
  xunlei: {
    name: "迅雷云盘",
    short: "迅雷",
    appName: "迅雷 App",
    badgeBg: "bg-[#f0f9ff]",
    badgeText: "text-[#0369a1]",
    ring: "ring-[#bae6fd]",
    dot: "bg-[#0284c7]",
    accentBorder: "hover:border-[#7dd3fc]",
    scanGuide: "打开迅雷 App 扫一扫，手机端确认登录后返回此弹窗点击「确认绑定」。",
  },
};

export function normalizeProvider(provider: string): PanProvider {
  if (provider === "quark" || provider === "xunlei") return provider;
  return "baidu";
}

export function ProviderBadge({ provider, size = "md" }: { provider: string; size?: "sm" | "md" }) {
  const key = normalizeProvider(provider);
  const meta = PROVIDER_META[key];
  const dim = size === "sm" ? "h-6 w-6 rounded-lg text-[11px]" : "h-9 w-9 rounded-xl text-xs";
  return (
    <span
      className={`inline-grid shrink-0 place-items-center font-bold ring-1 ring-inset ${dim} ${meta.badgeBg} ${meta.badgeText} ${meta.ring}`}
      aria-hidden="true"
    >
      {meta.short.slice(0, 1)}
    </span>
  );
}

function formatDateTime(value: string | null | undefined) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

function loginStepIndex(status: string) {
  if (status === "ready") return 2;
  if (status === "scanned") return 1;
  return 0;
}

function PanLoginDialog({
  provider,
  accountId,
  accountNickname,
  onClose,
  onDone,
}: {
  provider: PanProvider;
  accountId?: number;
  accountNickname?: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const meta = PROVIDER_META[provider];
  const [attempt, setAttempt] = useState(0);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [status, setStatus] = useState("waiting");
  const [nickname, setNickname] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const sessionRef = useRef<string | null>(null);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  useEffect(() => {
    let stopped = false;
    let timer = 0;
    setSessionId(null);
    setStatus("waiting");
    setNickname(null);
    setError("");

    async function poll(id: string) {
      try {
        const next = await api.panLoginStatus(provider, id);
        if (stopped) return;
        setStatus(next.status);
        setNickname(next.nickname);
        if (next.status === "waiting" || next.status === "scanned") {
          timer = window.setTimeout(() => poll(id), 2000);
        }
      } catch (caught) {
        if (!stopped) setError(caught instanceof Error ? caught.message : "登录状态查询失败");
      }
    }

    api
      .startPanLogin(provider, accountId)
      .then((started) => {
        if (stopped) {
          void api.cancelPanLogin(provider, started.id);
          return;
        }
        sessionRef.current = started.id;
        setSessionId(started.id);
        return poll(started.id);
      })
      .catch((caught: Error) => {
        if (!stopped) setError(caught.message);
      });

    return () => {
      stopped = true;
      window.clearTimeout(timer);
      if (sessionRef.current) {
        const prev = sessionRef.current;
        sessionRef.current = null;
        void api.cancelPanLogin(provider, prev);
      }
    };
  }, [accountId, provider, attempt]);

  async function confirm() {
    if (!sessionRef.current) return;
    setPending(true);
    setError("");
    const id = sessionRef.current;
    sessionRef.current = null;
    try {
      await api.confirmPanLogin(provider, id);
      onDone();
    } catch (caught) {
      sessionRef.current = id;
      setError(caught instanceof Error ? caught.message : "绑定失败");
    } finally {
      setPending(false);
    }
  }

  const currentStep = loginStepIndex(status);
  const steps = ["App 扫码", "手机确认", "完成绑定"];

  return (
    <div
      className="fixed inset-0 z-50 grid place-items-center bg-ink/45 px-4 backdrop-blur-[2px]"
      role="presentation"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="pan-login-title"
        className="w-full max-w-md overflow-hidden rounded-2xl border border-line bg-white shadow-[0_24px_64px_rgba(19,78,74,0.18)]"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-line/70 px-6 py-4">
          <div className="flex items-center gap-3">
            <ProviderBadge provider={provider} />
            <div>
              <h2 id="pan-login-title" className="text-base font-bold text-ink">
                {accountId ? `重新登录 · ${meta.name}` : `绑定${meta.name}`}
              </h2>
              <p className="mt-0.5 text-xs text-ink/55">
                {accountNickname ? `当前账号：${accountNickname}` : `使用 ${meta.appName} 扫码授权，无需提取 Cookie`}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭弹窗"
            className="grid h-8 w-8 place-items-center rounded-lg text-ink/45 hover:bg-muted hover:text-ink"
          >
            <svg width="16" height="16" viewBox="0 0 18 18" fill="none" aria-hidden="true">
              <path d="M5 5l8 8M13 5l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        <div className="px-6 py-5">
          {/* 3-step progress bar */}
          <div className="grid grid-cols-3 gap-2">
            {steps.map((label, idx) => {
              const active = idx <= currentStep && status !== "expired";
              return (
                <div key={label} className="flex flex-col items-center gap-1.5">
                  <div
                    className={`h-1 w-full rounded-full transition-colors ${
                      active ? "bg-primary" : "bg-muted"
                    }`}
                  />
                  <span className={`text-[11px] font-semibold ${active ? "text-primary-dark" : "text-ink/40"}`}>
                    {idx + 1}. {label}
                  </span>
                </div>
              );
            })}
          </div>

          {/* QR / status frame */}
          <div className="mt-5 flex flex-col items-center">
            {status === "ready" ? (
              <div className="flex w-full flex-col items-center rounded-2xl border border-emerald-200 bg-emerald-50/70 px-5 py-8 text-center">
                <span className="grid h-12 w-12 place-items-center rounded-full bg-emerald-600 text-white">
                  <svg width="22" height="22" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                    <path
                      d="M4.5 10.5 8 14l7.5-8"
                      stroke="currentColor"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </span>
                <p className="mt-3 text-sm font-bold text-emerald-900">
                  已获取授权：{nickname ?? `${meta.short}账号`}
                </p>
                <p className="mt-1 text-xs text-emerald-700">点击下方「确认绑定」即可保存该账号</p>
              </div>
            ) : status === "expired" ? (
              <div className="flex w-full flex-col items-center rounded-2xl border border-amber-200 bg-amber-50/70 px-5 py-8 text-center">
                <p className="text-sm font-semibold text-amber-900">二维码已过期</p>
                <p className="mt-1 text-xs text-amber-700">点击下方按钮重新生成二维码</p>
                <button
                  type="button"
                  onClick={() => setAttempt((n) => n + 1)}
                  className="btn btn-secondary mt-4 h-9 px-4 text-xs"
                >
                  刷新二维码
                </button>
              </div>
            ) : (
              <div className="relative rounded-2xl border border-line bg-white p-3.5 shadow-xs">
                {sessionId ? (
                  <img
                    src={`/api/accounts/${provider}/login/${sessionId}/qrcode`}
                    alt={`${meta.name}登录二维码`}
                    className="h-52 w-52 bg-white object-contain"
                  />
                ) : (
                  <div className="grid h-52 w-52 place-items-center rounded-xl bg-[#f8fafc]">
                    <div className="flex flex-col items-center gap-2 text-xs text-ink/50">
                      <span className="loading-spin" />
                      <span>正在生成二维码…</span>
                    </div>
                  </div>
                )}
                {status === "scanned" ? (
                  <div className="absolute inset-0 grid place-items-center rounded-2xl bg-white/90 px-4 text-center backdrop-blur-[1px]">
                    <div>
                      <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 px-3 py-1 text-xs font-semibold text-emerald-800">
                        <span className="h-2 w-2 rounded-full bg-emerald-500" />
                        已扫码
                      </span>
                      <p className="mt-2 text-xs font-medium text-ink/75">请在手机上点击「确认登录」</p>
                    </div>
                  </div>
                ) : null}
              </div>
            )}
          </div>

          {status !== "ready" && status !== "expired" ? (
            <div className="mt-4 space-y-2.5">
              {sessionId ? (
                <div className="flex justify-center">
                  <a
                    href={`/api/accounts/${provider}/login/${sessionId}/qrcode`}
                    download={`${provider}-qrcode.png`}
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-white px-3 text-xs font-semibold text-primary-dark hover:border-primary"
                  >
                    保存二维码图片
                  </a>
                </div>
              ) : null}
              <p className="rounded-xl bg-[#f8fafc] px-3.5 py-2.5 text-xs leading-5 text-ink/65">
                {meta.scanGuide}
                <span className="mt-1 block text-ink/50">
                  手机单机使用：可保存或长按二维码存至相册，再打开 {meta.appName} 扫一扫选择相册识别。
                </span>
              </p>
            </div>
          ) : null}

          {error ? <p className="alert mt-4">{error}</p> : null}
        </div>

        <div className="flex items-center justify-end gap-2.5 border-t border-line/70 bg-[#fafcfb] px-6 py-3.5">
          <button type="button" onClick={onClose} className="btn btn-secondary h-9 px-4 text-xs">
            取消
          </button>
          <button
            type="button"
            disabled={status !== "ready" || pending}
            onClick={confirm}
            className="btn btn-primary h-9 px-4 text-xs"
          >
            {pending ? "正在保存…" : "确认绑定"}
          </button>
        </div>
      </div>
    </div>
  );
}

function UnbindConfirmDialog({
  account,
  pending,
  onCancel,
  onConfirm,
}: {
  account: PanAccount;
  pending: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const meta = PROVIDER_META[normalizeProvider(account.provider)];

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !pending) onCancel();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onCancel, pending]);

  return (
    <div
      className="fixed inset-0 z-40 grid place-items-center bg-ink/45 px-4 backdrop-blur-[2px]"
      role="presentation"
      onClick={() => {
        if (!pending) onCancel();
      }}
    >
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="unbind-dialog-title"
        className="w-full max-w-md overflow-hidden rounded-2xl border border-line bg-white shadow-[0_24px_64px_rgba(19,78,74,0.18)]"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="p-6">
          <div className="flex items-start gap-3.5">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-red-50 text-danger">
              <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                <path
                  d="M10 6.5v4.5m0 3h.01M8.6 3.2 2.4 14a1.6 1.6 0 0 0 1.4 2.4h12.4a1.6 1.6 0 0 0 1.4-2.4L11.4 3.2a1.6 1.6 0 0 0-2.8 0Z"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </span>
            <div>
              <h2 id="unbind-dialog-title" className="text-base font-bold text-ink">
                确认解绑「{account.nickname}」？
              </h2>
              <p className="mt-1.5 text-sm leading-6 text-ink/65">
                解绑该{meta.name}账号后，与其关联的同步目录、任务记录与统计数据将被一并移除，且无法恢复。
              </p>
            </div>
          </div>
        </div>
        <div className="flex items-center justify-end gap-2.5 border-t border-line/70 bg-[#fafcfb] px-6 py-3.5">
          <button
            type="button"
            disabled={pending}
            onClick={onCancel}
            className="btn btn-secondary h-9 px-4 text-xs"
          >
            取消
          </button>
          <button
            type="button"
            disabled={pending}
            onClick={onConfirm}
            className="inline-flex h-9 items-center justify-center rounded-xl bg-danger px-4 text-xs font-bold text-white transition-colors hover:bg-red-700 disabled:opacity-55"
          >
            {pending ? "正在解绑…" : "确认解绑"}
          </button>
        </div>
      </div>
    </div>
  );
}

export default function PanAccountsPanel({
  accounts,
  loading,
  onReload,
  onNotify,
}: {
  accounts: PanAccount[];
  loading: boolean;
  onReload: () => Promise<void>;
  onNotify: (kind: "success" | "error", message: string) => void;
}) {
  const [providerFilter, setProviderFilter] = useState<"all" | PanProvider>("all");
  const [onlyExpired, setOnlyExpired] = useState(false);
  const [loginFor, setLoginFor] = useState<{
    provider: PanProvider;
    accountId?: number;
    accountNickname?: string;
  } | null>(null);
  const [unbindTarget, setUnbindTarget] = useState<PanAccount | null>(null);
  const [unbindPending, setUnbindPending] = useState(false);

  const stats = useMemo(() => {
    const valid = accounts.filter((row) => row.status === "valid").length;
    const expired = accounts.length - valid;
    const byProvider: Record<PanProvider, number> = { baidu: 0, quark: 0, xunlei: 0 };
    for (const row of accounts) {
      byProvider[normalizeProvider(row.provider)] += 1;
    }
    return { total: accounts.length, valid, expired, byProvider };
  }, [accounts]);

  const filtered = useMemo(() => {
    return accounts.filter((row) => {
      if (providerFilter !== "all" && normalizeProvider(row.provider) !== providerFilter) {
        return false;
      }
      if (onlyExpired && row.status === "valid") {
        return false;
      }
      return true;
    });
  }, [accounts, providerFilter, onlyExpired]);

  async function confirmUnbind() {
    if (!unbindTarget) return;
    setUnbindPending(true);
    try {
      await api.unbindAccount(unbindTarget.id);
      const name = unbindTarget.nickname;
      setUnbindTarget(null);
      await onReload();
      onNotify("success", `已解绑账号「${name}」`);
    } catch (caught) {
      onNotify("error", caught instanceof Error ? caught.message : "解绑失败");
    } finally {
      setUnbindPending(false);
    }
  }

  return (
    <div className="space-y-5">
      {/* KPI summary strip */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-2xl border border-line bg-white px-5 py-4">
          <p className="text-xs font-medium text-ink/55">已接入网盘</p>
          <div className="mt-1.5 flex items-baseline justify-between gap-2">
            <span className="text-2xl font-extrabold tracking-tight text-ink tabular-nums">
              {loading ? "—" : stats.total}
            </span>
            <span className="text-[11px] text-ink/50">
              百度 {stats.byProvider.baidu} · 夸克 {stats.byProvider.quark} · 迅雷 {stats.byProvider.xunlei}
            </span>
          </div>
        </div>
        <div className="rounded-2xl border border-line bg-white px-5 py-4">
          <p className="text-xs font-medium text-ink/55">运行正常</p>
          <div className="mt-1.5 flex items-center gap-2">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" />
            <span className="text-2xl font-extrabold tracking-tight text-ink tabular-nums">
              {loading ? "—" : stats.valid}
            </span>
            <span className="text-xs text-ink/45">可正常浏览、转存与同步</span>
          </div>
        </div>
        <button
          type="button"
          onClick={() => {
            if (stats.expired > 0) setOnlyExpired((v) => !v);
          }}
          className={`rounded-2xl border px-5 py-4 text-left transition-colors ${
            stats.expired > 0
              ? onlyExpired
                ? "border-red-300 bg-red-50/80 ring-1 ring-red-200"
                : "border-red-200 bg-red-50/40 hover:bg-red-50/70"
              : "cursor-default border-line bg-white"
          }`}
        >
          <div className="flex items-center justify-between gap-2">
            <p className={`text-xs font-medium ${stats.expired > 0 ? "text-red-700" : "text-ink/55"}`}>
              登录已失效
            </p>
            {stats.expired > 0 ? (
              <span className="text-[11px] font-semibold text-red-600">
                {onlyExpired ? "已筛选" : "点击筛选"}
              </span>
            ) : null}
          </div>
          <div className="mt-1.5 flex items-center gap-2">
            <span
              className={`h-2.5 w-2.5 rounded-full ${
                stats.expired > 0 ? "bg-red-500" : "bg-ink/20"
              }`}
            />
            <span
              className={`text-2xl font-extrabold tracking-tight tabular-nums ${
                stats.expired > 0 ? "text-red-700" : "text-ink"
              }`}
            >
              {loading ? "—" : stats.expired}
            </span>
            <span className="text-xs text-ink/45">
              {stats.expired > 0 ? "需重新扫码恢复会话" : "全部会话有效"}
            </span>
          </div>
        </button>
      </div>

      {/* Quick Connect Providers */}
      <section className="rounded-2xl border border-line bg-white p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-ink">接入新网盘</h2>
            <p className="mt-0.5 text-xs text-ink/55">
              官方 App 扫码授权，自动托管登录态，无需手动抓取 Cookie。
            </p>
          </div>
        </div>
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          {PAN_PROVIDERS.map((provider) => {
            const meta = PROVIDER_META[provider];
            const count = stats.byProvider[provider];
            return (
              <button
                key={provider}
                type="button"
                onClick={() => setLoginFor({ provider })}
                className={`group flex items-center justify-between gap-3 rounded-xl border border-line bg-[#fafcfb] px-4 py-3.5 text-left transition-all hover:bg-white hover:shadow-xs ${meta.accentBorder}`}
              >
                <div className="flex min-w-0 items-center gap-3">
                  <ProviderBadge provider={provider} />
                  <div className="min-w-0">
                    <p className="text-sm font-bold text-ink">{meta.name}</p>
                    <p className="mt-0.5 text-xs text-ink/50">
                      {count > 0 ? `已接入 ${count} 个账号` : "点击扫码接入"}
                    </p>
                  </div>
                </div>
                <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-line bg-white text-ink/60 transition-colors group-hover:border-primary group-hover:text-primary-dark">
                  <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <path
                      d="M8 3.5v9M3.5 8h9"
                      stroke="currentColor"
                      strokeWidth="1.6"
                      strokeLinecap="round"
                    />
                  </svg>
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* Account Table Card */}
      <section className="overflow-hidden rounded-2xl border border-line bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line/70 px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {(["all", ...PAN_PROVIDERS] as const).map((key) => {
              const active = providerFilter === key;
              const label = key === "all" ? "全部平台" : PROVIDER_META[key].short;
              const count = key === "all" ? stats.total : stats.byProvider[key];
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setProviderFilter(key)}
                  className={`inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-semibold transition-colors ${
                    active
                      ? "bg-primary text-white"
                      : "bg-muted/70 text-ink/70 hover:bg-muted hover:text-ink"
                  }`}
                >
                  <span>{label}</span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[10px] tabular-nums ${
                      active ? "bg-white/20 text-white" : "bg-white text-ink/55"
                    }`}
                  >
                    {count}
                  </span>
                </button>
              );
            })}
          </div>
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-ink/70">
            <input
              type="checkbox"
              checked={onlyExpired}
              onChange={(event) => setOnlyExpired(event.target.checked)}
              className="h-3.5 w-3.5 rounded accent-primary"
            />
            仅看失效账号
          </label>
        </div>

        {loading ? (
          <div className="flex items-center justify-center gap-2.5 px-6 py-14 text-sm text-ink/50">
            <span className="loading-spin" />
            <span>正在加载网盘账号…</span>
          </div>
        ) : filtered.length === 0 ? (
          <div className="px-6 py-14 text-center">
            <p className="text-sm font-semibold text-ink/75">
              {accounts.length === 0 ? "尚未绑定任何网盘账号" : "当前筛选条件下没有匹配的账号"}
            </p>
            <p className="mt-1 text-xs text-ink/50">
              {accounts.length === 0
                ? "点击上方任意网盘卡片，扫码即可完成接入。"
                : "可切换平台筛选或取消「仅看失效账号」。"}
            </p>
            {accounts.length > 0 ? (
              <button
                type="button"
                onClick={() => {
                  setProviderFilter("all");
                  setOnlyExpired(false);
                }}
                className="btn btn-secondary mt-4 h-8 px-3.5 text-xs"
              >
                重置筛选
              </button>
            ) : null}
          </div>
        ) : (
          <>
            {/* Desktop table */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-line/70 bg-[#f8fafc] text-xs font-semibold text-ink/55">
                  <tr>
                    <th className="px-5 py-3">网盘账号</th>
                    <th className="px-4 py-3">会话状态</th>
                    <th className="px-4 py-3">最近更新</th>
                    <th className="px-4 py-3">最近同步</th>
                    <th className="px-5 py-3 text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line/60">
                  {filtered.map((account) => {
                    const provider = normalizeProvider(account.provider);
                    const meta = PROVIDER_META[provider];
                    const isValid = account.status === "valid";
                    return (
                      <tr key={account.id} className="transition-colors hover:bg-[#fafcfb]">
                        <td className="px-5 py-3.5">
                          <div className="flex items-center gap-3">
                            <ProviderBadge provider={provider} />
                            <div className="min-w-0">
                              <p className="truncate font-semibold text-ink">{account.nickname}</p>
                              <p className="mt-0.5 text-xs text-ink/45">
                                {meta.name} · ID #{account.id}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-4 py-3.5">
                          {isValid ? (
                            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-700 ring-1 ring-inset ring-emerald-200/80">
                              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                              运行正常
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1.5 rounded-full bg-red-50 px-2.5 py-1 text-xs font-semibold text-red-700 ring-1 ring-inset ring-red-200/80">
                              <span className="h-1.5 w-1.5 rounded-full bg-red-500" />
                              登录已失效
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-3.5 text-xs text-ink/60 tabular-nums">
                          {formatDateTime(account.updated_at)}
                        </td>
                        <td className="px-4 py-3.5 text-xs text-ink/60 tabular-nums">
                          {formatDateTime(account.last_synced_at)}
                        </td>
                        <td className="px-5 py-3.5">
                          <div className="flex items-center justify-end gap-2">
                            <button
                              type="button"
                              onClick={() =>
                                setLoginFor({
                                  provider,
                                  accountId: account.id,
                                  accountNickname: account.nickname,
                                })
                              }
                              className={
                                isValid
                                  ? "inline-flex h-8 items-center rounded-lg border border-line bg-white px-3 text-xs font-semibold text-ink/80 transition-colors hover:border-primary hover:text-primary-dark"
                                  : "inline-flex h-8 items-center rounded-lg bg-accent px-3 text-xs font-semibold text-white transition-colors hover:bg-[#c2410c]"
                              }
                            >
                              {isValid ? "刷新登录" : "重新扫码"}
                            </button>
                            <button
                              type="button"
                              onClick={() => setUnbindTarget(account)}
                              className="inline-flex h-8 items-center rounded-lg px-2.5 text-xs font-semibold text-ink/50 transition-colors hover:bg-red-50 hover:text-danger"
                            >
                              解绑
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Mobile card list */}
            <div className="divide-y divide-line/60 md:hidden">
              {filtered.map((account) => {
                const provider = normalizeProvider(account.provider);
                const meta = PROVIDER_META[provider];
                const isValid = account.status === "valid";
                return (
                  <div key={account.id} className="p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex min-w-0 items-center gap-3">
                        <ProviderBadge provider={provider} />
                        <div className="min-w-0">
                          <p className="truncate text-sm font-bold text-ink">{account.nickname}</p>
                          <p className="text-xs text-ink/50">
                            {meta.name} · #{account.id}
                          </p>
                        </div>
                      </div>
                      {isValid ? (
                        <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
                          <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                          正常
                        </span>
                      ) : (
                        <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-red-50 px-2.5 py-0.5 text-[11px] font-semibold text-red-700">
                          <span className="h-1.5 w-1.5 rounded-full bg-red-500" />
                          已失效
                        </span>
                      )}
                    </div>
                    <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink/50 tabular-nums">
                      <span>更新：{formatDateTime(account.updated_at)}</span>
                      <span>同步：{formatDateTime(account.last_synced_at)}</span>
                    </div>
                    <div className="mt-3 flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          setLoginFor({
                            provider,
                            accountId: account.id,
                            accountNickname: account.nickname,
                          })
                        }
                        className={
                          isValid
                            ? "btn btn-secondary h-8 flex-1 text-xs"
                            : "btn btn-primary h-8 flex-1 text-xs"
                        }
                      >
                        {isValid ? "刷新登录" : "重新扫码"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setUnbindTarget(account)}
                        className="inline-flex h-8 items-center justify-center rounded-xl border border-red-200 px-3 text-xs font-semibold text-danger hover:bg-red-50"
                      >
                        解绑
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </section>

      {loginFor !== null ? (
        <PanLoginDialog
          provider={loginFor.provider}
          accountId={loginFor.accountId}
          accountNickname={loginFor.accountNickname}
          onClose={() => setLoginFor(null)}
          onDone={() => {
            const label = loginFor.accountId ? "登录状态已更新" : `${PROVIDER_META[loginFor.provider].name}绑定成功`;
            setLoginFor(null);
            onReload()
              .then(() => onNotify("success", label))
              .catch((caught: Error) => onNotify("error", caught.message));
          }}
        />
      ) : null}

      {unbindTarget !== null ? (
        <UnbindConfirmDialog
          account={unbindTarget}
          pending={unbindPending}
          onCancel={() => setUnbindTarget(null)}
          onConfirm={() => void confirmUnbind()}
        />
      ) : null}
    </div>
  );
}
