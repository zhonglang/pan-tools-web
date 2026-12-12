import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import type { PanAccount } from "../api";

const providerName: Record<string, string> = { baidu: "百度网盘", quark: "夸克", xunlei: "迅雷" };
const providerOrder = ["baidu", "quark", "xunlei"];

function groupedAccounts(rows: PanAccount[]) {
  const order = [...providerOrder];
  for (const row of rows) {
    if (!order.includes(row.provider)) order.push(row.provider);
  }
  return order
    .map((provider) => ({
      provider,
      label: providerName[provider] ?? provider,
      accounts: rows.filter((row) => row.provider === provider),
    }))
    .filter((group) => group.accounts.length > 0);
}

export default function AccountRail({
  accounts,
  accountId,
  onSelect,
}: {
  accounts: PanAccount[];
  accountId: number | null;
  onSelect: (account: PanAccount) => void;
}) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const activeAccount = accounts.find((item) => item.id === accountId) ?? null;

  useEffect(() => {
    if (!sheetOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setSheetOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [sheetOpen]);

  return (
    <>
      {/* Mobile compact account switcher bar */}
      <div className="border-b border-line bg-white px-3 py-2.5 lg:hidden">
        {accounts.length === 0 ? (
          <div className="flex items-center justify-between gap-2 text-xs text-ink/60">
            <span>还没有绑定网盘账号</span>
            <Link
              to="/settings?tab=accounts"
              className="rounded-lg bg-primary/10 px-2.5 py-1.5 font-semibold text-primary-dark"
            >
              去绑定 →
            </Link>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setSheetOpen(true)}
            className="flex w-full items-center justify-between gap-3 rounded-xl border border-line bg-[#fafcfb] px-3 py-2 text-left active:bg-muted"
          >
            <span className="flex min-w-0 items-center gap-2.5">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-muted text-xs font-bold text-primary-dark">
                {(providerName[activeAccount?.provider ?? ""] ?? "盘").slice(0, 1)}
              </span>
              <span className="min-w-0">
                <span className="block truncate text-sm font-bold text-ink">
                  {activeAccount ? activeAccount.nickname : "选择网盘账号"}
                </span>
                <span className="block truncate text-[11px] text-ink/50">
                  {activeAccount
                    ? `${providerName[activeAccount.provider] ?? activeAccount.provider} · ${
                        activeAccount.status === "valid" ? "已登录" : "已失效"
                      }`
                    : `共 ${accounts.length} 个网盘`}
                </span>
              </span>
            </span>
            <span className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-white px-2.5 py-1 text-xs font-semibold text-ink/70 ring-1 ring-line">
              切换 ({accounts.length})
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
          </button>
        )}
      </div>

      {/* Mobile account selector bottom sheet */}
      {sheetOpen ? (
        <div
          className="fixed inset-0 z-50 flex items-end bg-ink/45 backdrop-blur-[2px] lg:hidden"
          role="presentation"
          onClick={() => setSheetOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="切换网盘账号"
            className="flex max-h-[75dvh] w-full flex-col rounded-t-2xl bg-white pb-[env(safe-area-inset-bottom)] shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-line px-4 py-3.5">
              <p className="text-sm font-bold text-ink">切换网盘账号</p>
              <button
                type="button"
                onClick={() => setSheetOpen(false)}
                className="rounded-lg px-2 py-1 text-xs font-semibold text-ink/55 hover:bg-muted"
              >
                关闭
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
              {groupedAccounts(accounts).map((group) => (
                <div key={group.provider}>
                  <p className="mb-1.5 px-1 text-xs font-bold text-ink/45">{group.label}</p>
                  <div className="space-y-1.5">
                    {group.accounts.map((item) => {
                      const active = item.id === accountId;
                      return (
                        <button
                          key={item.id}
                          type="button"
                          onClick={() => {
                            onSelect(item);
                            setSheetOpen(false);
                          }}
                          className={`flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left ${
                            active
                              ? "bg-primary/10 ring-1 ring-primary/30"
                              : "border border-line bg-white hover:bg-[#fafcfb]"
                          }`}
                        >
                          <span className="flex min-w-0 items-center gap-2.5">
                            <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-muted text-xs font-bold text-primary-dark">
                              {(providerName[item.provider] ?? "盘").slice(0, 1)}
                            </span>
                            <span className="min-w-0">
                              <span className="block truncate text-sm font-semibold text-ink">{item.nickname}</span>
                              <span className="block text-xs text-ink/50">
                                {item.status === "valid" ? "运行正常" : "登录已失效，请重新扫码"}
                              </span>
                            </span>
                          </span>
                          {active ? (
                            <span className="shrink-0 rounded-full bg-primary px-2 py-0.5 text-[11px] font-semibold text-white">
                              当前
                            </span>
                          ) : null}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : null}

      {/* Desktop fixed left rail */}
      <aside className="hidden w-[232px] shrink-0 flex-col border-r border-line bg-white lg:flex">
        <div className="px-4 py-4">
          <p className="text-sm font-semibold text-ink">网盘</p>
        </div>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-3 pb-3">
          {accounts.length === 0 ? (
            <p className="px-2 py-4 text-sm leading-6 text-ink/55">
              还没有网盘。先去
              <Link to="/settings?tab=accounts" className="font-medium text-primary-dark hover:underline">
                系统配置绑定网盘账号
              </Link>
              。
            </p>
          ) : null}
          {groupedAccounts(accounts).map((group) => (
            <div key={group.provider}>
              <p className="px-1 pb-1.5 text-[12px] font-semibold text-ink/40">{group.label}</p>
              <div className="space-y-1 pl-4">
                {group.accounts.map((item) => {
                  const active = item.id === accountId;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => onSelect(item)}
                      className={`flex w-full items-center gap-2.5 rounded-xl px-2 py-2.5 text-left ${
                        active ? "bg-muted ring-1 ring-primary/25" : "hover:bg-[#f7f8fa]"
                      }`}
                    >
                      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-muted text-[13px] font-semibold text-primary-dark">
                        {(providerName[item.provider] ?? "盘").slice(0, 1)}
                      </span>
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-semibold text-ink">{item.nickname}</span>
                        <span className="mt-0.5 block truncate text-xs text-[#8b909a]">
                          {item.status === "valid" ? "已登录" : "请重新登录"}
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </aside>
    </>
  );
}
