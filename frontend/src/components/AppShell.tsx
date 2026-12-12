import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import type { User } from "../api";
import BrandMark from "./BrandMark";

const SIDEBAR_KEY = "pan-tools.sidebar-collapsed";

type IconName = "cloud" | "folder" | "library" | "chart" | "list" | "download" | "gear" | "users" | "publish" | "monitor";

const items: readonly { to: string; label: string; shortLabel: string; end: boolean; icon: IconName }[] = [
  { to: "/transfer", label: "转存分享", shortLabel: "转存", end: false, icon: "folder" },
  { to: "/library", label: "资源库", shortLabel: "资源库", end: false, icon: "library" },
  { to: "/tieba", label: "数据监控", shortLabel: "监控", end: false, icon: "monitor" },
  { to: "/weibo", label: "内容发布", shortLabel: "发布", end: false, icon: "publish" },
  { to: "/stats", label: "数据概览", shortLabel: "概览", end: false, icon: "chart" },
  { to: "/jobs", label: "执行记录", shortLabel: "记录", end: false, icon: "list" },
  { to: "/downloads", label: "下载记录", shortLabel: "下载", end: false, icon: "download" },
  { to: "/settings", label: "系统配置", shortLabel: "配置", end: false, icon: "gear" },
];

const MOBILE_PRIMARY_PATHS = ["/transfer", "/library", "/weibo", "/stats"] as const;

function routeTitle(path: string) {
  if (path.startsWith("/jobs/")) return "任务详情";
  if (path === "/profile") return "个人信息";
  if (path.startsWith("/admin/users")) return "会员管理";
  const matched = items.find((item) => path === item.to || path.startsWith(`${item.to}/`));
  return matched?.label ?? "网盘工具";
}

function navClass(active: boolean, collapsed: boolean) {
  return `flex h-10 w-full items-center gap-2.5 rounded-xl text-sm font-semibold ${
    collapsed ? "justify-center px-0" : "px-2.5"
  } ${active ? "bg-primary text-white" : "text-ink/70 hover:bg-muted hover:text-ink"}`;
}

function loadCollapsed() {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === "1";
  } catch {
    return false;
  }
}

export default function AppShell({
  user,
  onLogout,
  children,
}: {
  user: User;
  onLogout: () => void;
  children: ReactNode;
}) {
  const path = useLocation().pathname;
  const bleed = path === "/transfer";
  const wide = path === "/stats" || path === "/tieba" || path === "/weibo" || path === "/settings";
  const initial = user.email.slice(0, 1).toUpperCase();
  const [collapsed, setCollapsed] = useState(loadCollapsed);
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [collapsed]);

  useEffect(() => {
    setDrawerOpen(false);
  }, [path]);

  useEffect(() => {
    if (!drawerOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setDrawerOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [drawerOpen]);

  const mobilePrimaryItems = MOBILE_PRIMARY_PATHS.map(
    (to) => items.find((item) => item.to === to)!,
  );
  const isSecondaryRoute = !MOBILE_PRIMARY_PATHS.some(
    (to) => path === to || path.startsWith(`${to}/`),
  );

  return (
    <div
      className={`min-h-dvh bg-canvas lg:grid ${
        collapsed ? "lg:grid-cols-[72px_minmax(0,1fr)]" : "lg:grid-cols-[232px_minmax(0,1fr)]"
      }`}
    >
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-white focus:px-3 focus:py-2 focus:text-sm focus:font-semibold focus:text-ink"
      >
        跳到主要内容
      </a>

      {/* Desktop Sidebar */}
      <aside className="sticky top-0 hidden h-dvh flex-col border-r border-line bg-white lg:flex">
        <div className={`pb-2 pt-5 ${collapsed ? "px-3" : "px-5"}`}>
          <BrandMark compact={collapsed} />
        </div>
        <nav className={`mt-4 flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto ${collapsed ? "px-2" : "px-3"}`} aria-label="主导航">
          {collapsed ? null : <p className="mb-1 px-2.5 text-[12px] font-semibold text-ink/40">菜单</p>}
          {items.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              title={collapsed ? item.label : undefined}
              className={({ isActive }) => navClass(isActive, collapsed)}
            >
              <NavIcon name={item.icon} />
              {collapsed ? <span className="sr-only">{item.label}</span> : <span className="truncate">{item.label}</span>}
            </NavLink>
          ))}
          {user.role === "admin" ? (
            <NavLink
              to="/admin/users"
              title={collapsed ? "会员管理" : undefined}
              className={({ isActive }) => navClass(isActive, collapsed)}
            >
              <NavIcon name="users" />
              {collapsed ? <span className="sr-only">会员管理</span> : <span className="truncate">会员管理</span>}
            </NavLink>
          ) : null}
        </nav>
        <div className={`border-t border-line ${collapsed ? "p-2" : "p-3"}`}>
          <NavLink
            to="/profile"
            title={collapsed ? user.email : undefined}
            className={({ isActive }) =>
              `flex items-center rounded-xl ${collapsed ? "justify-center px-0 py-2" : "gap-2.5 px-2 py-2"} ${
                isActive ? "bg-muted" : "hover:bg-muted"
              }`
            }
          >
            <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-primary/10 text-xs font-bold text-primary-dark">
              {initial}
            </span>
            {collapsed ? null : (
              <span className="min-w-0">
                <span className="block truncate text-[13px] font-semibold text-ink">{user.email}</span>
                <span className="block text-[11px] text-ink/45">
                  {user.role === "admin" ? "管理员" : user.effective_plan === "paid" ? "付费用户" : "普通用户"}
                </span>
              </span>
            )}
          </NavLink>
          <button
            type="button"
            onClick={onLogout}
            title={collapsed ? "退出登录" : undefined}
            className={`mt-1 flex h-10 w-full items-center rounded-xl text-sm font-semibold text-ink/60 hover:bg-muted hover:text-ink ${
              collapsed ? "justify-center px-0" : "px-2.5"
            }`}
          >
            {collapsed ? (
              <svg width="16" height="16" viewBox="0 0 18 18" fill="none" aria-hidden="true">
                <path
                  d="M7 3.5H4.5A1.5 1.5 0 0 0 3 5v8a1.5 1.5 0 0 0 1.5 1.5H7M11.5 12.5 15 9m0 0-3.5-3.5M15 9H7"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            ) : (
              "退出登录"
            )}
            {collapsed ? <span className="sr-only">退出登录</span> : null}
          </button>
          <button
            type="button"
            onClick={() => setCollapsed((value) => !value)}
            aria-expanded={!collapsed}
            aria-label={collapsed ? "展开导航" : "收起导航"}
            className={`mt-1 flex h-10 w-full items-center rounded-xl text-sm font-semibold text-ink/60 hover:bg-muted hover:text-ink ${
              collapsed ? "justify-center px-0" : "gap-2 px-2.5"
            }`}
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 18 18"
              fill="none"
              aria-hidden="true"
              className={collapsed ? "rotate-180" : ""}
            >
              <path d="M11 4.5 6.5 9 11 13.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            {collapsed ? null : <span>收起菜单</span>}
          </button>
        </div>
      </aside>

      <div className="min-w-0">
        {/* Mobile Top Bar */}
        <header className="sticky top-0 z-30 border-b border-line bg-white/95 backdrop-blur-sm lg:hidden">
          <div className="flex h-14 items-center justify-between gap-3 px-3">
            <div className="flex min-w-0 items-center gap-2">
              <button
                type="button"
                onClick={() => setDrawerOpen(true)}
                aria-label="打开导航菜单"
                aria-expanded={drawerOpen}
                className="grid h-10 w-10 shrink-0 place-items-center rounded-xl text-ink/75 hover:bg-muted"
              >
                <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                  <path d="M3.5 5.5h13M3.5 10h13M3.5 14.5h13" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
                </svg>
              </button>
              <span className="truncate text-[15px] font-extrabold tracking-tight text-ink">
                {routeTitle(path)}
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <NavLink
                to="/settings"
                aria-label="系统配置"
                className={({ isActive }) =>
                  `grid h-9 w-9 place-items-center rounded-xl ${
                    isActive ? "bg-primary/10 text-primary-dark" : "text-ink/60 hover:bg-muted"
                  }`
                }
              >
                <NavIcon name="gear" />
              </NavLink>
              <NavLink
                to="/profile"
                aria-label="个人信息"
                className="grid h-8 w-8 place-items-center rounded-full bg-primary/10 text-xs font-bold text-primary-dark ring-1 ring-primary/20"
              >
                {initial}
              </NavLink>
            </div>
          </div>
        </header>

        {/* Mobile Slide-Over Navigation Drawer */}
        {drawerOpen ? (
          <div
            className="fixed inset-0 z-50 bg-ink/45 backdrop-blur-[2px] lg:hidden"
            role="presentation"
            onClick={() => setDrawerOpen(false)}
          >
            <div
              role="dialog"
              aria-modal="true"
              aria-label="全部功能菜单"
              className="flex h-full w-[min(82vw,300px)] flex-col bg-white shadow-2xl"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-line px-4 py-4">
                <BrandMark />
                <button
                  type="button"
                  onClick={() => setDrawerOpen(false)}
                  aria-label="关闭菜单"
                  className="grid h-9 w-9 place-items-center rounded-xl text-ink/50 hover:bg-muted hover:text-ink"
                >
                  <svg width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
                    <path d="M5 5l8 8M13 5l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  </svg>
                </button>
              </div>
              <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-3" aria-label="移动端主导航">
                {items.map((item) => (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.end}
                    className={({ isActive }) => navClass(isActive, false)}
                  >
                    <NavIcon name={item.icon} />
                    <span className="truncate">{item.label}</span>
                  </NavLink>
                ))}
                {user.role === "admin" ? (
                  <NavLink
                    to="/admin/users"
                    className={({ isActive }) => navClass(isActive, false)}
                  >
                    <NavIcon name="users" />
                    <span className="truncate">会员管理</span>
                  </NavLink>
                ) : null}
              </nav>
              <div className="border-t border-line p-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))]">
                <NavLink
                  to="/profile"
                  className={({ isActive }) =>
                    `flex items-center gap-2.5 rounded-xl px-2.5 py-2.5 ${isActive ? "bg-muted" : "hover:bg-muted"}`
                  }
                >
                  <span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-primary/10 text-xs font-bold text-primary-dark">
                    {initial}
                  </span>
                  <span className="min-w-0">
                    <span className="block truncate text-sm font-semibold text-ink">{user.email}</span>
                    <span className="block text-xs text-ink/45">
                      {user.role === "admin" ? "管理员" : user.effective_plan === "paid" ? "付费用户" : "普通用户"}
                    </span>
                  </span>
                </NavLink>
                <button
                  type="button"
                  onClick={() => {
                    setDrawerOpen(false);
                    onLogout();
                  }}
                  className="mt-1.5 flex h-10 w-full items-center gap-2 rounded-xl px-2.5 text-sm font-semibold text-danger/85 hover:bg-red-50 hover:text-danger"
                >
                  <svg width="16" height="16" viewBox="0 0 18 18" fill="none" aria-hidden="true">
                    <path
                      d="M7 3.5H4.5A1.5 1.5 0 0 0 3 5v8a1.5 1.5 0 0 0 1.5 1.5H7M11.5 12.5 15 9m0 0-3.5-3.5M15 9H7"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                  退出登录
                </button>
              </div>
            </div>
          </div>
        ) : null}

        <main
          id="main"
          className={
            bleed
              ? "min-h-[calc(100dvh-3.5rem)] pb-[calc(4.25rem+env(safe-area-inset-bottom))] lg:h-dvh lg:min-h-0 lg:pb-0"
              : wide
                ? "mx-auto w-full max-w-[1440px] px-4 pt-5 pb-[calc(5.25rem+env(safe-area-inset-bottom))] sm:px-6 lg:px-8 lg:py-8"
                : "mx-auto w-full max-w-6xl px-4 pt-5 pb-[calc(5.25rem+env(safe-area-inset-bottom))] sm:px-6 lg:px-8 lg:py-8"
          }
        >
          {children}
        </main>

        {/* Mobile Bottom Tab Bar */}
        <nav
          aria-label="底部主导航"
          className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-sm lg:hidden"
        >
          <div className="grid h-16 grid-cols-5">
            {mobilePrimaryItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  `flex flex-col items-center justify-center gap-1 text-[11px] font-semibold transition-colors ${
                    isActive ? "text-primary" : "text-ink/50"
                  }`
                }
              >
                <NavIcon name={item.icon} />
                <span>{item.shortLabel}</span>
              </NavLink>
            ))}
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              className={`flex flex-col items-center justify-center gap-1 text-[11px] font-semibold transition-colors ${
                isSecondaryRoute || drawerOpen ? "text-primary" : "text-ink/50"
              }`}
            >
              <svg width="16" height="16" viewBox="0 0 18 18" fill="none" aria-hidden="true">
                <rect x="2.75" y="2.75" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.5" />
                <rect x="10.25" y="2.75" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.5" />
                <rect x="2.75" y="10.25" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.5" />
                <rect x="10.25" y="10.25" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.5" />
              </svg>
              <span>更多</span>
            </button>
          </div>
        </nav>
      </div>
    </div>
  );
}

function NavIcon({ name }: { name: IconName }) {
  const common = { width: 16, height: 16, viewBox: "0 0 18 18", fill: "none", "aria-hidden": true as const };
  if (name === "cloud") {
    return (
      <svg {...common}>
        <path
          d="M5 13.5h7.2a2.8 2.8 0 0 0 .4-5.6 3.6 3.6 0 0 0-6.9 1.1A2.3 2.3 0 0 0 5 13.5Z"
          stroke="currentColor"
          strokeWidth="1.5"
        />
      </svg>
    );
  }
  if (name === "folder") {
    return (
      <svg {...common}>
        <path
          d="M2.5 5.5A1.5 1.5 0 0 1 4 4h3l1.5 1.5H14A1.5 1.5 0 0 1 15.5 7v6a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 13v-7.5Z"
          stroke="currentColor"
          strokeWidth="1.5"
        />
      </svg>
    );
  }
  if (name === "library") {
    return (
      <svg {...common}>
        <path
          d="M3 4.5h12M3 9h12M3 13.5h12"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
        />
      </svg>
    );
  }
  if (name === "publish") {
    return (
      <svg {...common}>
        <path
          d="M15.2 3.2 8.5 9.9M15.2 3.2 11 15.2l-2.5-5.3-5.3-2.5 12-4.2Z"
          stroke="currentColor"
          strokeWidth="1.45"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  if (name === "monitor") {
    return (
      <svg {...common}>
        <path
          d="M2.5 9s2.5-4.2 6.5-4.2S15.5 9 15.5 9 13 13.2 9 13.2 2.5 9 2.5 9Z"
          stroke="currentColor"
          strokeWidth="1.45"
          strokeLinejoin="round"
        />
        <circle cx="9" cy="9" r="1.9" stroke="currentColor" strokeWidth="1.45" />
      </svg>
    );
  }
  if (name === "chart") {
    return (
      <svg {...common}>
        <path d="M3.5 14.5V9.5M9 14.5V5.5M14.5 14.5V3.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
    );
  }
  if (name === "download") {
    return (
      <svg {...common}>
        <path
          d="M9 3.5v8m0 0-3-3m3 3 3-3M3.5 14.5h11"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  if (name === "gear") {
    return (
      <svg {...common}>
        <circle cx="9" cy="9" r="2.5" stroke="currentColor" strokeWidth="1.5" />
        <path
          d="M9 2.5v1.6M9 13.9v1.6M2.5 9h1.6M13.9 9h1.6M4.4 4.4l1.1 1.1M12.5 12.5l1.1 1.1M13.6 4.4l-1.1 1.1M5.5 12.5l-1.1 1.1"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
        />
      </svg>
    );
  }
  if (name === "users") {
    return (
      <svg {...common}>
        <circle cx="7" cy="6.5" r="2.25" stroke="currentColor" strokeWidth="1.5" />
        <path d="M3 14a4 4 0 0 1 8 0" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        <circle cx="12.5" cy="7.2" r="1.7" stroke="currentColor" strokeWidth="1.4" />
        <path d="M12.2 11a3.2 3.2 0 0 1 3.3 3" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
      </svg>
    );
  }
  return (
    <svg {...common}>
      <path d="M4 5.5h10M4 9h10M4 12.5h6.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}
