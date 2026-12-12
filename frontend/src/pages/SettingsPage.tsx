import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, type LinkedRenameMember, type PanAccount } from "../api";
import FolderPicker, { type FolderCrumb } from "../components/FolderPicker";
import PageHeader from "../components/PageHeader";
import PanAccountsPanel, {
  PROVIDER_META,
  ProviderBadge,
  type PanProvider,
} from "../components/settings/PanAccountsPanel";

type DraftSource = {
  key: string;
  account_id: number | "";
  directory: string;
  label: string;
  trail: FolderCrumb[];
  is_primary?: boolean;
};

type PickerTarget =
  | { kind: "sync"; index: number }
  | { kind: "linked"; group: number; index: number }
  | { kind: "manju" };

type ManjuImageDraft = {
  account_id: number | "";
  directory: string;
  label: string;
  trail: FolderCrumb[];
};

type SettingsTab = "accounts" | "passwords" | "sync" | "linked" | "manju";

const VALID_TABS: SettingsTab[] = ["accounts", "passwords", "sync", "linked", "manju"];

function isValidTab(value: string | null): value is SettingsTab {
  return value !== null && (VALID_TABS as string[]).includes(value);
}

function membersToGroups(rows: LinkedRenameMember[]): DraftSource[][] {
  const buckets = new Map<number, DraftSource[]>();
  const ordered = [...rows].sort(
    (a, b) =>
      a.group_order - b.group_order ||
      Number(b.is_primary) - Number(a.is_primary) ||
      a.sort_order - b.sort_order,
  );
  for (const row of ordered) {
    const list = buckets.get(row.group_order) ?? [];
    list.push({
      key: String(row.id),
      account_id: row.account_id,
      directory: row.directory,
      label: row.label,
      is_primary: row.is_primary,
      trail:
        row.directory === "/"
          ? [{ name: "根目录", path: "/" }]
          : [
              { name: "根目录", path: "/" },
              {
                name: row.label.split(" / ").filter(Boolean).at(-1) || "已选目录",
                path: row.directory,
              },
            ],
    });
    buckets.set(row.group_order, list);
  }
  return [...buckets.values()];
}

function providerLabel(provider: string) {
  if (provider === "quark") return "夸克";
  if (provider === "xunlei") return "迅雷";
  return "百度";
}

function usesFileId(provider: string | undefined) {
  return provider === "quark" || provider === "xunlei";
}

function newDraft(accountId: number | "" = "", isPrimary = false): DraftSource {
  return {
    key: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    account_id: accountId,
    directory: "/",
    label: "",
    trail: [{ name: "根目录", path: "/" }],
    is_primary: isPrimary,
  };
}

function rowsToDrafts(
  rows: { id: number; account_id: number; directory: string; label: string; is_primary?: boolean }[],
): DraftSource[] {
  return rows.map((row) => ({
    key: String(row.id),
    account_id: row.account_id,
    directory: row.directory,
    label: row.label,
    is_primary: Boolean(row.is_primary),
    trail:
      row.directory === "/"
        ? [{ name: "根目录", path: "/" }]
        : [
            { name: "根目录", path: "/" },
            {
              name: row.label.split(" / ").filter(Boolean).at(-1) || "已选目录",
              path: row.directory,
            },
          ],
  }));
}

function pathLabelFor(source: DraftSource, account: PanAccount | undefined) {
  return (
    source.label ||
    (usesFileId(account?.provider)
      ? source.trail.map((item) => item.name).join(" / ") || source.directory
      : source.directory)
  );
}

function randomExtractCode() {
  const alphabet = "abcdefghjkmnpqrstuvwxyz23456789";
  let result = "";
  for (let i = 0; i < 4; i += 1) {
    result += alphabet[Math.floor(Math.random() * alphabet.length)];
  }
  return result;
}

function serializeSync(rows: DraftSource[]) {
  return JSON.stringify(
    rows.map((row) => ({
      account_id: row.account_id,
      directory: row.directory,
      label: row.label.trim(),
    })),
  );
}

function serializeLinked(groups: DraftSource[][]) {
  return JSON.stringify(
    groups.map((group) =>
      group.map((row) => ({
        account_id: row.account_id,
        directory: row.directory,
        label: row.label.trim(),
        is_primary: Boolean(row.is_primary),
      })),
    ),
  );
}

function serializeManju(prompt: string, img: ManjuImageDraft) {
  return JSON.stringify({
    prompt,
    account_id: img.account_id,
    directory: img.directory,
    label: img.label.trim(),
  });
}

function NavIcon({ name }: { name: SettingsTab }) {
  const common = { width: 16, height: 16, viewBox: "0 0 18 18", fill: "none", "aria-hidden": true as const };
  if (name === "accounts") {
    return (
      <svg {...common}>
        <path
          d="M5 13.5h7.2a2.8 2.8 0 0 0 .4-5.6 3.6 3.6 0 0 0-6.9 1.1A2.3 2.3 0 0 0 5 13.5Z"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  if (name === "passwords") {
    return (
      <svg {...common}>
        <path
          d="M11 7.5a3 3 0 1 1-2.54 2.96L4 14.9V16h1.5v-1.25h1.5v-1.5h1.25l1.05-1.05A3 3 0 0 1 11 7.5Z"
          stroke="currentColor"
          strokeWidth="1.45"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="11.5" cy="6.5" r="0.9" fill="currentColor" />
      </svg>
    );
  }
  if (name === "sync") {
    return (
      <svg {...common}>
        <path
          d="M14.5 9a5.5 5.5 0 0 1-9.45 3.8M3.5 9a5.5 5.5 0 0 1 9.45-3.8"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
        />
        <path
          d="M13 3.3v2.4h-2.4M5 14.7v-2.4h2.4"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  if (name === "linked") {
    return (
      <svg {...common}>
        <path
          d="M7.5 10.5 10.5 7.5M6.3 7.5 4.9 8.9a2.5 2.5 0 1 0 3.5 3.5l1.4-1.4M11.7 10.5l1.4-1.4a2.5 2.5 0 0 0-3.5-3.5L8.2 7"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  return (
    <svg {...common}>
      <path
        d="M9 2.75 10.35 6.4 14 7.75 10.35 9.1 9 12.75 7.65 9.1 4 7.75 7.65 6.4 9 2.75ZM13.75 11.5l.6 1.65 1.65.6-1.65.6-.6 1.65-.6-1.65-1.65-.6 1.65-.6.6-1.65Z"
        stroke="currentColor"
        strokeWidth="1.35"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function NoDriveAccountsBanner({ onGoAccounts }: { onGoAccounts: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3.5">
      <div className="text-xs leading-5 text-amber-900">
        <p className="font-semibold">尚未绑定有效的网盘账号</p>
        <p className="mt-0.5 text-amber-800/80">请先接入至少一个百度、夸克或迅雷网盘账号，再配置目录规则。</p>
      </div>
      <button
        type="button"
        onClick={onGoAccounts}
        className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg bg-amber-600 px-3 text-xs font-semibold text-white transition-colors hover:bg-amber-700"
      >
        前往绑定网盘账号
        <span aria-hidden="true">→</span>
      </button>
    </div>
  );
}

export default function SettingsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get("tab");
  const tab: SettingsTab = isValidTab(tabParam) ? tabParam : "accounts";

  const [accounts, setAccounts] = useState<PanAccount[]>([]);
  const [loading, setLoading] = useState(true);

  const [notice, setNotice] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  // Passwords
  const [baiduPassword, setBaiduPassword] = useState("");
  const [quarkPassword, setQuarkPassword] = useState("");
  const [xunleiPassword, setXunleiPassword] = useState("");
  const [savedPasswords, setSavedPasswords] = useState({ baidu: "", quark: "", xunlei: "" });
  const [pending, setPending] = useState(false);

  // Sync sources
  const [sources, setSources] = useState<DraftSource[]>([]);
  const [savedSourcesSnapshot, setSavedSourcesSnapshot] = useState<DraftSource[]>([]);
  const [syncPending, setSyncPending] = useState(false);

  // Linked rename
  const [linkedGroups, setLinkedGroups] = useState<DraftSource[][]>([]);
  const [savedLinkedSnapshot, setSavedLinkedSnapshot] = useState<DraftSource[][]>([]);
  const [collapsedGroups, setCollapsedGroups] = useState<Set<number>>(new Set());
  const [linkedPending, setLinkedPending] = useState(false);

  // Manju publish config
  const [manjuPrompt, setManjuPrompt] = useState("");
  const [manjuImage, setManjuImage] = useState<ManjuImageDraft>({
    account_id: "",
    directory: "/",
    label: "",
    trail: [{ name: "根目录", path: "/" }],
  });
  const [savedManjuSnapshot, setSavedManjuSnapshot] = useState<{
    prompt: string;
    image: ManjuImageDraft;
  }>({
    prompt: "",
    image: { account_id: "", directory: "/", label: "", trail: [{ name: "根目录", path: "/" }] },
  });
  const [manjuPending, setManjuPending] = useState(false);

  const [picking, setPicking] = useState<PickerTarget | null>(null);

  function switchTab(next: SettingsTab) {
    setSearchParams({ tab: next }, { replace: true });
    setNotice(null);
    setPicking(null);
  }

  const notify = useCallback((kind: "success" | "error", text: string) => {
    setNotice({ kind, text });
  }, []);

  const loadAll = useCallback(async () => {
    const [passwords, accountRows, syncRows, linked, manju, imageSource] = await Promise.all([
      api.sharePasswords(),
      api.accounts(),
      api.librarySyncSources(),
      api.linkedRenameConfig(),
      api.weiboManjuPrompt().catch(() => ({ prompt: "" })),
      api.weiboManjuImageSource().catch(() => null),
    ]);
    const bp = passwords.baidu_password ?? "";
    const qp = passwords.quark_password ?? "";
    const xp = passwords.xunlei_password ?? "";
    setBaiduPassword(bp);
    setQuarkPassword(qp);
    setXunleiPassword(xp);
    setSavedPasswords({ baidu: bp, quark: qp, xunlei: xp });

    setAccounts(accountRows);

    const syncDrafts = syncRows.length ? rowsToDrafts(syncRows) : [];
    setSources(syncDrafts);
    setSavedSourcesSnapshot(syncDrafts);

    const groups = linked.members.length ? membersToGroups(linked.members) : [];
    setLinkedGroups(groups);
    setSavedLinkedSnapshot(groups);
    setCollapsedGroups(new Set(groups.map((_, index) => index)));

    const promptText = manju.prompt ?? "";
    setManjuPrompt(promptText);
    const drives = accountRows.filter(
      (row) =>
        (row.provider === "baidu" || row.provider === "quark" || row.provider === "xunlei") &&
        row.status === "valid",
    );
    const defaultBaidu = drives.find((row) => row.provider === "baidu");
    const nextManjuImage: ManjuImageDraft = imageSource
      ? {
          account_id: imageSource.account_id,
          directory: imageSource.directory,
          label: imageSource.label,
          trail:
            imageSource.directory === "/"
              ? [{ name: "根目录", path: "/" }]
              : [
                  { name: "根目录", path: "/" },
                  {
                    name: imageSource.label.split(" / ").filter(Boolean).at(-1) || "已选目录",
                    path: imageSource.directory,
                  },
                ],
        }
      : {
          account_id: defaultBaidu?.id ?? "",
          directory: "/",
          label: "",
          trail: [{ name: "根目录", path: "/" }],
        };
    setManjuImage(nextManjuImage);
    setSavedManjuSnapshot({ prompt: promptText, image: nextManjuImage });
  }, []);

  useEffect(() => {
    loadAll()
      .catch((caught: Error) => setNotice({ kind: "error", text: caught.message }))
      .finally(() => setLoading(false));
  }, [loadAll]);

  const driveAccounts = useMemo(
    () =>
      accounts.filter(
        (row) =>
          (row.provider === "baidu" || row.provider === "quark" || row.provider === "xunlei") &&
          row.status === "valid",
      ),
    [accounts],
  );

  const expiredAccountsCount = useMemo(
    () => accounts.filter((row) => row.status !== "valid").length,
    [accounts],
  );

  const configuredPasswordsCount = useMemo(
    () => [baiduPassword, quarkPassword, xunleiPassword].filter((v) => v.trim().length > 0).length,
    [baiduPassword, quarkPassword, xunleiPassword],
  );

  const passwordsDirty =
    baiduPassword !== savedPasswords.baidu ||
    quarkPassword !== savedPasswords.quark ||
    xunleiPassword !== savedPasswords.xunlei;

  const syncDirty = serializeSync(sources) !== serializeSync(savedSourcesSnapshot);
  const linkedDirty = serializeLinked(linkedGroups) !== serializeLinked(savedLinkedSnapshot);
  const manjuDirty =
    serializeManju(manjuPrompt, manjuImage) !==
    serializeManju(savedManjuSnapshot.prompt, savedManjuSnapshot.image);

  async function submitPasswords() {
    setPending(true);
    setNotice(null);
    try {
      const row = await api.saveSharePasswords(baiduPassword, quarkPassword, xunleiPassword);
      const bp = row.baidu_password ?? "";
      const qp = row.quark_password ?? "";
      const xp = row.xunlei_password ?? "";
      setBaiduPassword(bp);
      setQuarkPassword(qp);
      setXunleiPassword(xp);
      setSavedPasswords({ baidu: bp, quark: qp, xunlei: xp });
      notify("success", "默认提取码已保存");
    } catch (caught) {
      notify("error", caught instanceof Error ? caught.message : "保存失败");
    } finally {
      setPending(false);
    }
  }

  async function submitSources() {
    setSyncPending(true);
    setNotice(null);
    try {
      for (const [index, source] of sources.entries()) {
        if (source.account_id === "") throw new Error(`第 ${index + 1} 条同步目录请选择账号`);
        if (!source.directory.trim()) throw new Error(`第 ${index + 1} 条同步目录请选择目录`);
      }
      const rows = await api.saveLibrarySyncSources(
        sources.map((source, index) => ({
          account_id: Number(source.account_id),
          directory: source.directory,
          label: source.label.trim(),
          sort_order: index,
        })),
      );
      const next = rowsToDrafts(rows);
      setSources(next);
      setSavedSourcesSnapshot(next);
      notify("success", "资源库同步目录已保存");
    } catch (caught) {
      notify("error", caught instanceof Error ? caught.message : "保存失败");
    } finally {
      setSyncPending(false);
    }
  }

  async function submitLinked() {
    setLinkedPending(true);
    setNotice(null);
    try {
      const filled = linkedGroups.filter((group) => group.length > 0);
      if (filled.length === 0) {
        const savedRows = await api.saveLinkedRenameConfig([]);
        const next = savedRows.members.length ? membersToGroups(savedRows.members) : [];
        setLinkedGroups(next);
        setSavedLinkedSnapshot(next);
        notify("success", "已清空关联重命名配置");
        return;
      }
      for (const [groupIndex, group] of filled.entries()) {
        const title = `规则组 ${groupIndex + 1}`;
        for (const [index, source] of group.entries()) {
          if (source.account_id === "") throw new Error(`${title}第 ${index + 1} 条请选择账号`);
          if (!source.directory.trim()) throw new Error(`${title}第 ${index + 1} 条请选择目录`);
        }
        if (group.filter((row) => row.is_primary).length !== 1) {
          throw new Error(`${title}需要且只能设置一个主目录`);
        }
        if (group.length < 2) {
          throw new Error(`${title}请至少再添加一个关联目录`);
        }
      }
      const savedRows = await api.saveLinkedRenameConfig(
        filled.flatMap((group, groupIndex) =>
          group.map((source, index) => ({
            account_id: Number(source.account_id),
            directory: source.directory,
            label: source.label.trim(),
            is_primary: Boolean(source.is_primary),
            group_order: groupIndex,
            sort_order: index,
          })),
        ),
      );
      const next = membersToGroups(savedRows.members);
      setLinkedGroups(next);
      setSavedLinkedSnapshot(next);
      notify("success", "关联重命名规则已保存");
    } catch (caught) {
      notify("error", caught instanceof Error ? caught.message : "保存失败");
    } finally {
      setLinkedPending(false);
    }
  }

  async function submitManjuPrompt() {
    setManjuPending(true);
    setNotice(null);
    try {
      const cleaned = manjuPrompt.trim();
      if (!cleaned) throw new Error("文案提示词不能为空");
      if (manjuImage.account_id === "") throw new Error("请选择配图网盘账号");
      if (!manjuImage.directory.trim()) throw new Error("请选择配图网盘目录");
      const [row] = await Promise.all([
        api.saveWeiboManjuPrompt(cleaned),
        api.saveWeiboManjuImageSource({
          account_id: Number(manjuImage.account_id),
          directory: manjuImage.directory,
          label: manjuImage.label.trim(),
        }),
      ]);
      setManjuPrompt(row.prompt);
      setSavedManjuSnapshot({ prompt: row.prompt, image: manjuImage });
      notify("success", "漫剧发布配置已保存");
    } catch (caught) {
      notify("error", caught instanceof Error ? caught.message : "保存失败");
    } finally {
      setManjuPending(false);
    }
  }

  function moveSyncRow(index: number, delta: -1 | 1) {
    setSources((rows) => {
      const target = index + delta;
      if (target < 0 || target >= rows.length) return rows;
      const copy = [...rows];
      const [item] = copy.splice(index, 1);
      copy.splice(target, 0, item);
      return copy;
    });
  }

  const pickingRow = picking
    ? picking.kind === "manju"
      ? manjuImage
      : picking.kind === "linked"
        ? linkedGroups[picking.group]?.[picking.index]
        : sources[picking.index]
    : null;
  const pickingAccount =
    pickingRow && pickingRow.account_id !== ""
      ? accounts.find((row) => row.id === pickingRow.account_id)
      : undefined;

  const navGroups: {
    heading: string;
    items: {
      id: SettingsTab;
      label: string;
      badge?: string;
      alert?: boolean;
      dirty?: boolean;
    }[];
  }[] = [
    {
      heading: "连接与资产",
      items: [
        {
          id: "accounts",
          label: "网盘账号",
          badge: loading ? undefined : expiredAccountsCount > 0 ? `${expiredAccountsCount} 失效` : String(accounts.length),
          alert: expiredAccountsCount > 0,
        },
      ],
    },
    {
      heading: "网盘自动化",
      items: [
        {
          id: "passwords",
          label: "默认提取码",
          badge: loading ? undefined : `${configuredPasswordsCount}/3`,
          dirty: passwordsDirty,
        },
        {
          id: "sync",
          label: "资源库同步",
          badge: loading ? undefined : String(sources.length),
          dirty: syncDirty,
        },
        {
          id: "linked",
          label: "关联重命名",
          badge: loading ? undefined : String(linkedGroups.length),
          dirty: linkedDirty,
        },
      ],
    },
    {
      heading: "内容与 AI",
      items: [
        {
          id: "manju",
          label: "漫剧发布配置",
          dirty: manjuDirty,
        },
      ],
    },
  ];

  const flatNavItems = navGroups.flatMap((group) => group.items);

  const passwordFields: {
    provider: PanProvider;
    value: string;
    setValue: (next: string) => void;
    ariaLabel: string;
  }[] = [
    {
      provider: "baidu",
      value: baiduPassword,
      setValue: setBaiduPassword,
      ariaLabel: "百度网盘默认提取码",
    },
    {
      provider: "quark",
      value: quarkPassword,
      setValue: setQuarkPassword,
      ariaLabel: "夸克网盘默认提取码",
    },
    {
      provider: "xunlei",
      value: xunleiPassword,
      setValue: setXunleiPassword,
      ariaLabel: "迅雷网盘默认提取码",
    },
  ];

  const manjuSelectedAccount =
    manjuImage.account_id !== "" ? accounts.find((a) => a.id === manjuImage.account_id) : undefined;

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="系统配置"
        description="集中管理网盘账号接入、默认提取码、目录同步策略与漫剧 AI 发布配置。"
      />

      {/* Mobile horizontal nav */}
      <nav
        className="mb-5 flex gap-1.5 overflow-x-auto rounded-2xl border border-line bg-white p-1.5 lg:hidden"
        aria-label="配置分类"
      >
        {flatNavItems.map((item) => {
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => switchTab(item.id)}
              className={`inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl px-3 text-xs font-semibold transition-colors ${
                active ? "bg-primary text-white" : "text-ink/70 hover:bg-muted hover:text-ink"
              }`}
            >
              <NavIcon name={item.id} />
              <span>{item.label}</span>
              {item.badge ? (
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[10px] tabular-nums ${
                    active
                      ? "bg-white/20 text-white"
                      : item.alert
                        ? "bg-red-100 text-red-700"
                        : "bg-muted text-ink/60"
                  }`}
                >
                  {item.badge}
                </span>
              ) : null}
            </button>
          );
        })}
      </nav>

      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[248px_minmax(0,1fr)]">
        {/* Desktop left grouped navigation */}
        <aside className="hidden rounded-2xl border border-line bg-white p-3 lg:sticky lg:top-6 lg:block">
          <nav className="space-y-5" aria-label="系统配置导航">
            {navGroups.map((group) => (
              <div key={group.heading}>
                <p className="px-2.5 pb-1.5 text-[11px] font-bold tracking-wider text-ink/40 uppercase">
                  {group.heading}
                </p>
                <div className="space-y-1">
                  {group.items.map((item) => {
                    const active = tab === item.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => switchTab(item.id)}
                        aria-current={active ? "page" : undefined}
                        className={`flex h-10 w-full items-center justify-between gap-2 rounded-xl px-2.5 text-sm transition-colors ${
                          active
                            ? "bg-primary/10 font-bold text-primary-dark ring-1 ring-inset ring-primary/20"
                            : "font-medium text-ink/70 hover:bg-muted/70 hover:text-ink"
                        }`}
                      >
                        <span className="flex min-w-0 items-center gap-2.5">
                          <span className={active ? "text-primary" : "text-ink/45"}>
                            <NavIcon name={item.id} />
                          </span>
                          <span className="truncate">{item.label}</span>
                        </span>
                        <span className="flex shrink-0 items-center gap-1.5">
                          {item.dirty ? (
                            <span
                              className="h-2 w-2 rounded-full bg-amber-500"
                              title="有未保存的更改"
                            />
                          ) : null}
                          {item.badge ? (
                            <span
                              className={`rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums ${
                                item.alert
                                  ? "bg-red-100 text-red-700"
                                  : active
                                    ? "bg-white text-primary-dark"
                                    : "bg-muted text-ink/55"
                              }`}
                            >
                              {item.badge}
                            </span>
                          ) : null}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </nav>
        </aside>

        {/* Right workspace */}
        <div className="min-w-0 space-y-4">
          {notice ? (
            <div
              role={notice.kind === "error" ? "alert" : "status"}
              className={`flex items-center justify-between gap-3 rounded-xl border px-4 py-3 text-sm font-medium ${
                notice.kind === "error"
                  ? "border-red-200 bg-red-50 text-danger"
                  : "border-emerald-200 bg-emerald-50 text-emerald-800"
              }`}
            >
              <div className="flex items-center gap-2">
                <span
                  className={`h-2 w-2 shrink-0 rounded-full ${
                    notice.kind === "error" ? "bg-red-500" : "bg-emerald-500"
                  }`}
                />
                <span>{notice.text}</span>
              </div>
              <button
                type="button"
                onClick={() => setNotice(null)}
                aria-label="关闭提示"
                className="rounded-lg p-1 opacity-60 hover:bg-black/5 hover:opacity-100"
              >
                <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                  <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            </div>
          ) : null}

          {/* TAB 1: 网盘账号 */}
          {tab === "accounts" ? (
            <PanAccountsPanel
              accounts={accounts}
              loading={loading}
              onReload={loadAll}
              onNotify={notify}
            />
          ) : null}

          {/* TAB 2: 默认提取码 */}
          {tab === "passwords" ? (
            <form
              className="overflow-hidden rounded-2xl border border-line bg-white"
              onSubmit={(event) => {
                event.preventDefault();
                void submitPasswords();
              }}
            >
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-line/70 px-6 py-5">
                <div>
                  <h2 className="text-base font-bold text-ink">默认提取码</h2>
                  <p className="mt-1 text-xs leading-5 text-ink/55">
                    批量创建加密分享链接时自动填充对应网盘的 4 位提取码；留空则由分享时手动输入或平台随机生成。
                  </p>
                </div>
                {passwordsDirty ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1 text-xs font-semibold text-amber-800 ring-1 ring-inset ring-amber-200">
                    <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                    有未保存的更改
                  </span>
                ) : null}
              </div>

              <div className="grid grid-cols-1 gap-4 p-6 md:grid-cols-3">
                {passwordFields.map((field) => {
                  const meta = PROVIDER_META[field.provider];
                  const hasValue = field.value.trim().length > 0;
                  return (
                    <div
                      key={field.provider}
                      className="flex flex-col justify-between rounded-xl border border-line bg-[#fafcfb] p-4 transition-colors focus-within:border-primary focus-within:bg-white"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2.5">
                          <ProviderBadge provider={field.provider} size="sm" />
                          <span className="text-sm font-bold text-ink">{meta.name}</span>
                        </div>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                            hasValue
                              ? "bg-emerald-50 text-emerald-700"
                              : "bg-muted text-ink/45"
                          }`}
                        >
                          {hasValue ? "已配置" : "留空"}
                        </span>
                      </div>

                      <div className="mt-4">
                        <input
                          className="h-11 w-full rounded-xl border border-line bg-white px-3.5 text-center font-mono text-base font-bold tracking-[0.28em] text-ink outline-none placeholder:font-sans placeholder:text-xs placeholder:font-normal placeholder:tracking-normal placeholder:text-ink/35 focus:border-primary"
                          value={field.value}
                          maxLength={4}
                          placeholder="输入 4 位字母或数字"
                          aria-label={field.ariaLabel}
                          disabled={loading}
                          onChange={(event) => field.setValue(event.target.value)}
                        />
                      </div>

                      <div className="mt-3 flex items-center justify-between gap-2">
                        <button
                          type="button"
                          disabled={loading}
                          onClick={() => field.setValue(randomExtractCode())}
                          className="text-xs font-semibold text-primary-dark hover:underline disabled:opacity-50"
                        >
                          随机生成
                        </button>
                        <button
                          type="button"
                          disabled={loading || !hasValue}
                          onClick={() => field.setValue("")}
                          className="text-xs font-medium text-ink/45 hover:text-danger disabled:opacity-35"
                        >
                          清空
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line/70 bg-[#fafcfb] px-6 py-4">
                <p className="text-xs text-ink/50">仅支持 4 位英文字母或数字，实时作用于后续分享任务。</p>
                <div className="flex items-center gap-2.5">
                  {passwordsDirty ? (
                    <button
                      type="button"
                      disabled={pending}
                      onClick={() => {
                        setBaiduPassword(savedPasswords.baidu);
                        setQuarkPassword(savedPasswords.quark);
                        setXunleiPassword(savedPasswords.xunlei);
                      }}
                      className="btn btn-secondary h-9 px-4 text-xs"
                    >
                      还原更改
                    </button>
                  ) : null}
                  <button
                    type="submit"
                    className="btn btn-primary h-9 px-5 text-xs"
                    disabled={pending || loading}
                  >
                    {pending ? "正在保存…" : "保存提取码"}
                  </button>
                </div>
              </div>
            </form>
          ) : null}

          {/* TAB 3: 资源库同步 */}
          {tab === "sync" ? (
            <section className="overflow-hidden rounded-2xl border border-line bg-white">
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-line/70 px-6 py-5">
                <div className="max-w-2xl">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <h2 className="text-base font-bold text-ink">资源库同步目录</h2>
                    {syncDirty ? (
                      <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800 ring-1 ring-inset ring-amber-200">
                        <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                        未保存
                      </span>
                    ) : null}
                  </div>
                  <p className="mt-1 text-xs leading-5 text-ink/55">
                    在「资源库」执行同步时，系统将按下方顺序扫描这些目录的文件夹名，更新已有资源的完结状态与集数；同序号以排在后面的目录为准。
                  </p>
                </div>
                <button
                  type="button"
                  disabled={loading || driveAccounts.length === 0}
                  onClick={() => setSources((rows) => [...rows, newDraft(driveAccounts[0]?.id ?? "")])}
                  className="btn btn-secondary h-9 shrink-0 px-3.5 text-xs"
                >
                  + 添加同步目录
                </button>
              </div>

              <div className="space-y-3 p-6">
                {driveAccounts.length === 0 && !loading ? (
                  <NoDriveAccountsBanner onGoAccounts={() => switchTab("accounts")} />
                ) : null}

                {sources.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-line bg-[#fafcfb] px-6 py-12 text-center">
                    <p className="text-sm font-semibold text-ink/75">尚未配置同步目录</p>
                    <p className="mt-1 text-xs text-ink/50">
                      添加包含剧集文件夹的网盘目录后，即可在资源库一键同步更新进度。
                    </p>
                    {driveAccounts.length > 0 ? (
                      <button
                        type="button"
                        onClick={() => setSources([newDraft(driveAccounts[0]?.id ?? "")])}
                        className="btn btn-secondary mt-4 h-9 px-4 text-xs"
                      >
                        + 添加第一个同步目录
                      </button>
                    ) : null}
                  </div>
                ) : (
                  <div className="space-y-2.5">
                    {/* Column header (desktop) */}
                    <div className="hidden grid-cols-[64px_minmax(0,4fr)_minmax(0,5fr)_minmax(0,3fr)_36px] items-center gap-3 px-3 text-[11px] font-bold tracking-wide text-ink/45 uppercase lg:grid">
                      <span>优先级</span>
                      <span>所属网盘账号</span>
                      <span>扫描目录</span>
                      <span>备注名称</span>
                      <span className="text-right">操作</span>
                    </div>

                    {sources.map((source, index) => {
                      const account =
                        source.account_id === ""
                          ? undefined
                          : accounts.find((row) => row.id === source.account_id);
                      return (
                        <div
                          key={source.key}
                          className="grid grid-cols-1 items-center gap-3 rounded-xl border border-line bg-[#fafcfb] p-3 transition-colors hover:border-primary/40 hover:bg-white lg:grid-cols-[64px_minmax(0,4fr)_minmax(0,5fr)_minmax(0,3fr)_36px]"
                        >
                          {/* Priority badge + reorder */}
                          <div className="flex items-center justify-between gap-1 lg:justify-start">
                            <span className="inline-grid h-7 w-7 place-items-center rounded-lg bg-muted font-mono text-xs font-bold text-ink/75">
                              {String(index + 1).padStart(2, "0")}
                            </span>
                            <div className="flex items-center gap-0.5 lg:flex-col">
                              <button
                                type="button"
                                disabled={index === 0}
                                onClick={() => moveSyncRow(index, -1)}
                                aria-label={`上移第 ${index + 1} 条`}
                                title="上移"
                                className="grid h-5 w-5 place-items-center rounded text-ink/45 hover:bg-muted hover:text-ink disabled:opacity-25"
                              >
                                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                                  <path d="M4 10l4-4 4 4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                                </svg>
                              </button>
                              <button
                                type="button"
                                disabled={index === sources.length - 1}
                                onClick={() => moveSyncRow(index, 1)}
                                aria-label={`下移第 ${index + 1} 条`}
                                title="下移"
                                className="grid h-5 w-5 place-items-center rounded text-ink/45 hover:bg-muted hover:text-ink disabled:opacity-25"
                              >
                                <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                                  <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                                </svg>
                              </button>
                            </div>
                          </div>

                          {/* Account selector */}
                          <div>
                            <span className="mb-1 block text-[11px] font-semibold text-ink/50 lg:hidden">账号</span>
                            <select
                              className="h-9 w-full rounded-lg border border-line bg-white px-2.5 text-xs font-medium text-ink outline-none focus:border-primary"
                              value={source.account_id === "" ? "" : String(source.account_id)}
                              disabled={loading}
                              onChange={(event) => {
                                const nextId = event.target.value ? Number(event.target.value) : "";
                                setSources((rows) =>
                                  rows.map((row, i) =>
                                    i === index
                                      ? {
                                          ...row,
                                          account_id: nextId,
                                          directory: "/",
                                          label: "",
                                          trail: [{ name: "根目录", path: "/" }],
                                        }
                                      : row,
                                  ),
                                );
                              }}
                            >
                              <option value="">选择账号</option>
                              {driveAccounts.map((row) => (
                                <option key={row.id} value={row.id}>
                                  {providerLabel(row.provider)} · {row.nickname || `账号 ${row.id}`}
                                </option>
                              ))}
                            </select>
                          </div>

                          {/* Directory picker */}
                          <div>
                            <span className="mb-1 block text-[11px] font-semibold text-ink/50 lg:hidden">扫描目录</span>
                            <div className="flex items-center gap-1.5">
                              <input
                                className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-white px-2.5 text-xs text-ink/80 outline-none"
                                value={pathLabelFor(source, account)}
                                readOnly
                                aria-label={`sync 目录 ${index + 1}`}
                              />
                              <button
                                type="button"
                                disabled={loading || source.account_id === ""}
                                onClick={() => setPicking({ kind: "sync", index })}
                                className="inline-flex h-9 shrink-0 items-center rounded-lg border border-line bg-white px-2.5 text-xs font-semibold text-ink/80 hover:border-primary hover:text-primary-dark disabled:opacity-45"
                              >
                                选择
                              </button>
                            </div>
                          </div>

                          {/* Note */}
                          <div>
                            <span className="mb-1 block text-[11px] font-semibold text-ink/50 lg:hidden">备注（可选）</span>
                            <input
                              className="h-9 w-full rounded-lg border border-line bg-white px-2.5 text-xs text-ink outline-none placeholder:text-ink/35 focus:border-primary"
                              value={source.label}
                              placeholder="例如：漫剧已整理"
                              disabled={loading}
                              onChange={(event) => {
                                const value = event.target.value;
                                setSources((rows) =>
                                  rows.map((row, i) => (i === index ? { ...row, label: value } : row)),
                                );
                              }}
                            />
                          </div>

                          {/* Delete */}
                          <div className="flex justify-end">
                            <button
                              type="button"
                              aria-label={`删除第 ${index + 1} 条同步目录`}
                              title="删除"
                              onClick={() => setSources((rows) => rows.filter((_, i) => i !== index))}
                              className="grid h-8 w-8 place-items-center rounded-lg text-ink/40 transition-colors hover:bg-red-50 hover:text-danger"
                            >
                              <svg width="15" height="15" viewBox="0 0 18 18" fill="none" aria-hidden="true">
                                <path
                                  d="M3.5 5h11M7 5V3.5h4V5m-5.5 0 .7 9.5a1 1 0 0 0 1 .9h3.6a1 1 0 0 0 1-.9L12.5 5"
                                  stroke="currentColor"
                                  strokeWidth="1.45"
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                />
                              </svg>
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line/70 bg-[#fafcfb] px-6 py-4">
                <p className="text-xs text-ink/50">
                  共 {sources.length} 条目录规则 · 可通过左侧上下箭头调整扫描覆盖优先级。
                </p>
                <div className="flex items-center gap-2.5">
                  {syncDirty ? (
                    <button
                      type="button"
                      disabled={syncPending}
                      onClick={() => setSources(savedSourcesSnapshot)}
                      className="btn btn-secondary h-9 px-4 text-xs"
                    >
                      还原更改
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn btn-primary h-9 px-5 text-xs"
                    disabled={syncPending || loading}
                    onClick={() => void submitSources()}
                  >
                    {syncPending ? "正在保存…" : "保存同步目录"}
                  </button>
                </div>
              </div>
            </section>
          ) : null}

          {/* TAB 4: 关联重命名 */}
          {tab === "linked" ? (
            <section className="overflow-hidden rounded-2xl border border-line bg-white">
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-line/70 px-6 py-5">
                <div className="max-w-2xl">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <h2 className="text-base font-bold text-ink">关联重命名规则</h2>
                    {linkedDirty ? (
                      <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800 ring-1 ring-inset ring-amber-200">
                        <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                        未保存
                      </span>
                    ) : null}
                  </div>
                  <p className="mt-1 text-xs leading-5 text-ink/55">
                    每组指定 1 个主目录和若干关联目录。在「转存分享」进入主目录执行关联重命名时，会按文件夹名开头的数字序号，同步改名同组其余目录的对应项。
                  </p>
                </div>
                <button
                  type="button"
                  disabled={loading || driveAccounts.length === 0}
                  onClick={() => {
                    const nextIdx = linkedGroups.length;
                    setLinkedGroups((groups) => [...groups, [newDraft(driveAccounts[0]?.id ?? "", true)]]);
                    setCollapsedGroups((current) => {
                      const next = new Set(current);
                      next.delete(nextIdx);
                      return next;
                    });
                  }}
                  className="btn btn-secondary h-9 shrink-0 px-3.5 text-xs"
                >
                  + 新建规则组
                </button>
              </div>

              <div className="space-y-4 p-6">
                {driveAccounts.length === 0 && !loading ? (
                  <NoDriveAccountsBanner onGoAccounts={() => switchTab("accounts")} />
                ) : null}

                {linkedGroups.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-line bg-[#fafcfb] px-6 py-12 text-center">
                    <p className="text-sm font-semibold text-ink/75">尚未配置关联重命名规则</p>
                    <p className="mt-1 text-xs text-ink/50">
                      适合多网盘同步维护同一批资源，改名主目录时自动联动同步其他网盘目录。
                    </p>
                    {driveAccounts.length > 0 ? (
                      <button
                        type="button"
                        onClick={() => {
                          setLinkedGroups([[newDraft(driveAccounts[0]?.id ?? "", true)]]);
                          setCollapsedGroups(new Set());
                        }}
                        className="btn btn-secondary mt-4 h-9 px-4 text-xs"
                      >
                        + 创建第一组规则
                      </button>
                    ) : null}
                  </div>
                ) : (
                  <div className="space-y-3.5">
                    {linkedGroups.map((group, groupIndex) => {
                      const collapsed = collapsedGroups.has(groupIndex);
                      const primary = group.find((row) => row.is_primary) ?? group[0];
                      const primaryAccount =
                        primary && primary.account_id !== ""
                          ? accounts.find((a) => a.id === primary.account_id)
                          : undefined;
                      const summary = primary
                        ? pathLabelFor(primary, primaryAccount)
                        : "未选择主目录";
                      const secondaryCount = Math.max(0, group.length - 1);

                      return (
                        <div
                          key={group[0]?.key ?? groupIndex}
                          className="overflow-hidden rounded-xl border border-line bg-[#fafcfb]"
                        >
                          {/* Group accordion header */}
                          <div className="flex flex-wrap items-center justify-between gap-3 bg-white px-4 py-3">
                            <button
                              type="button"
                              className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                              aria-expanded={!collapsed}
                              aria-label={`${collapsed ? "展开" : "收起"}规则组 ${groupIndex + 1}`}
                              onClick={() =>
                                setCollapsedGroups((current) => {
                                  const next = new Set(current);
                                  if (next.has(groupIndex)) next.delete(groupIndex);
                                  else next.add(groupIndex);
                                  return next;
                                })
                              }
                            >
                              <svg
                                width="16"
                                height="16"
                                viewBox="0 0 18 18"
                                fill="none"
                                aria-hidden="true"
                                className={`shrink-0 text-ink/45 transition-transform ${
                                  collapsed ? "-rotate-90" : ""
                                }`}
                              >
                                <path
                                  d="M4.5 7 9 11.5 13.5 7"
                                  stroke="currentColor"
                                  strokeWidth="1.6"
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                />
                              </svg>
                              <span className="shrink-0 text-sm font-bold text-ink">
                                规则组 {groupIndex + 1}
                              </span>
                              <span className="inline-flex shrink-0 items-center rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-semibold text-primary-dark">
                                1 主 · {secondaryCount} 关联
                              </span>
                              <span className="truncate text-xs text-ink/50">{summary}</span>
                            </button>

                            <button
                              type="button"
                              className="shrink-0 rounded-lg px-2.5 py-1 text-xs font-semibold text-ink/50 hover:bg-red-50 hover:text-danger"
                              onClick={() => {
                                setLinkedGroups((groups) => groups.filter((_, i) => i !== groupIndex));
                                setCollapsedGroups((current) => {
                                  const next = new Set<number>();
                                  for (const idx of current) {
                                    if (idx < groupIndex) next.add(idx);
                                    else if (idx > groupIndex) next.add(idx - 1);
                                  }
                                  return next;
                                });
                              }}
                            >
                              删除规则组
                            </button>
                          </div>

                          {!collapsed ? (
                            <div className="space-y-2.5 border-t border-line/70 p-4">
                              {group.map((source, index) => {
                                const account =
                                  source.account_id === ""
                                    ? undefined
                                    : accounts.find((row) => row.id === source.account_id);
                                const isPrimary = Boolean(source.is_primary);
                                return (
                                  <div
                                    key={source.key}
                                    className={`grid grid-cols-1 items-center gap-3 rounded-xl border p-3 transition-colors lg:grid-cols-[112px_minmax(0,4fr)_minmax(0,5fr)_minmax(0,3fr)_36px] ${
                                      isPrimary
                                        ? "border-primary/45 bg-primary/[0.04]"
                                        : "border-line bg-white"
                                    }`}
                                  >
                                    {/* Role selector */}
                                    <div className="flex items-center">
                                      <button
                                        type="button"
                                        disabled={loading}
                                        onClick={() =>
                                          setLinkedGroups((groups) =>
                                            groups.map((rows, gIdx) =>
                                              gIdx === groupIndex
                                                ? rows.map((row, rIdx) => ({
                                                    ...row,
                                                    is_primary: rIdx === index,
                                                  }))
                                                : rows,
                                            ),
                                          )
                                        }
                                        className={`inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-semibold transition-colors ${
                                          isPrimary
                                            ? "bg-primary text-white"
                                            : "border border-line bg-[#fafcfb] text-ink/60 hover:border-primary hover:text-primary-dark"
                                        }`}
                                      >
                                        <span
                                          className={`h-2 w-2 rounded-full ${
                                            isPrimary ? "bg-white" : "border border-ink/35"
                                          }`}
                                        />
                                        {isPrimary ? "主目录" : "设为主目录"}
                                      </button>
                                    </div>

                                    {/* Account */}
                                    <div>
                                      <span className="mb-1 block text-[11px] font-semibold text-ink/50 lg:hidden">账号</span>
                                      <select
                                        className="h-9 w-full rounded-lg border border-line bg-white px-2.5 text-xs font-medium text-ink outline-none focus:border-primary"
                                        value={source.account_id === "" ? "" : String(source.account_id)}
                                        disabled={loading}
                                        onChange={(event) => {
                                          const nextId = event.target.value ? Number(event.target.value) : "";
                                          setLinkedGroups((groups) =>
                                            groups.map((rows, gIdx) =>
                                              gIdx === groupIndex
                                                ? rows.map((row, rIdx) =>
                                                    rIdx === index
                                                      ? {
                                                          ...row,
                                                          account_id: nextId,
                                                          directory: "/",
                                                          label: "",
                                                          trail: [{ name: "根目录", path: "/" }],
                                                        }
                                                      : row,
                                                  )
                                                : rows,
                                            ),
                                          );
                                        }}
                                      >
                                        <option value="">选择账号</option>
                                        {driveAccounts.map((row) => (
                                          <option key={row.id} value={row.id}>
                                            {providerLabel(row.provider)} · {row.nickname || `账号 ${row.id}`}
                                          </option>
                                        ))}
                                      </select>
                                    </div>

                                    {/* Directory */}
                                    <div>
                                      <span className="mb-1 block text-[11px] font-semibold text-ink/50 lg:hidden">目录</span>
                                      <div className="flex items-center gap-1.5">
                                        <input
                                          className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-white px-2.5 text-xs text-ink/80 outline-none"
                                          value={pathLabelFor(source, account)}
                                          readOnly
                                          aria-label={`linked 目录 ${index + 1}`}
                                        />
                                        <button
                                          type="button"
                                          disabled={loading || source.account_id === ""}
                                          onClick={() =>
                                            setPicking({ kind: "linked", group: groupIndex, index })
                                          }
                                          className="inline-flex h-9 shrink-0 items-center rounded-lg border border-line bg-white px-2.5 text-xs font-semibold text-ink/80 hover:border-primary hover:text-primary-dark disabled:opacity-45"
                                        >
                                          选择
                                        </button>
                                      </div>
                                    </div>

                                    {/* Note */}
                                    <div>
                                      <span className="mb-1 block text-[11px] font-semibold text-ink/50 lg:hidden">备注（可选）</span>
                                      <input
                                        className="h-9 w-full rounded-lg border border-line bg-white px-2.5 text-xs text-ink outline-none placeholder:text-ink/35 focus:border-primary"
                                        value={source.label}
                                        placeholder="备注（可选）"
                                        disabled={loading}
                                        onChange={(event) => {
                                          const value = event.target.value;
                                          setLinkedGroups((groups) =>
                                            groups.map((rows, gIdx) =>
                                              gIdx === groupIndex
                                                ? rows.map((row, rIdx) =>
                                                    rIdx === index ? { ...row, label: value } : row,
                                                  )
                                                : rows,
                                            ),
                                          );
                                        }}
                                      />
                                    </div>

                                    {/* Remove row */}
                                    <div className="flex justify-end">
                                      <button
                                        type="button"
                                        aria-label="删除目录"
                                        title="删除"
                                        onClick={() =>
                                          setLinkedGroups((groups) =>
                                            groups.map((rows, gIdx) => {
                                              if (gIdx !== groupIndex) return rows;
                                              const next = rows.filter((_, rIdx) => rIdx !== index);
                                              if (
                                                source.is_primary &&
                                                next.length > 0 &&
                                                !next.some((row) => row.is_primary)
                                              ) {
                                                next[0] = { ...next[0], is_primary: true };
                                              }
                                              return next;
                                            }),
                                          )
                                        }
                                        className="grid h-8 w-8 place-items-center rounded-lg text-ink/40 transition-colors hover:bg-red-50 hover:text-danger"
                                      >
                                        <svg width="15" height="15" viewBox="0 0 18 18" fill="none" aria-hidden="true">
                                          <path
                                            d="M3.5 5h11M7 5V3.5h4V5m-5.5 0 .7 9.5a1 1 0 0 0 1 .9h3.6a1 1 0 0 0 1-.9L12.5 5"
                                            stroke="currentColor"
                                            strokeWidth="1.45"
                                            strokeLinecap="round"
                                            strokeLinejoin="round"
                                          />
                                        </svg>
                                      </button>
                                    </div>
                                  </div>
                                );
                              })}

                              <div className="pt-1">
                                <button
                                  type="button"
                                  disabled={loading || driveAccounts.length === 0}
                                  onClick={() =>
                                    setLinkedGroups((groups) =>
                                      groups.map((rows, i) =>
                                        i === groupIndex
                                          ? [...rows, newDraft(driveAccounts[0]?.id ?? "", rows.length === 0)]
                                          : rows,
                                      ),
                                    )
                                  }
                                  className="inline-flex h-8 items-center rounded-lg border border-dashed border-line bg-white px-3 text-xs font-semibold text-ink/70 hover:border-primary hover:text-primary-dark disabled:opacity-45"
                                >
                                  + 添加关联目录
                                </button>
                              </div>
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line/70 bg-[#fafcfb] px-6 py-4">
                <p className="text-xs text-ink/50">
                  共 {linkedGroups.length} 组规则 · 每组需包含 1 个主目录和至少 1 个关联目录。
                </p>
                <div className="flex items-center gap-2.5">
                  {linkedDirty ? (
                    <button
                      type="button"
                      disabled={linkedPending}
                      onClick={() => setLinkedGroups(savedLinkedSnapshot)}
                      className="btn btn-secondary h-9 px-4 text-xs"
                    >
                      还原更改
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn btn-primary h-9 px-5 text-xs"
                    disabled={linkedPending || loading}
                    onClick={() => void submitLinked()}
                  >
                    {linkedPending ? "正在保存…" : "保存关联配置"}
                  </button>
                </div>
              </div>
            </section>
          ) : null}

          {/* TAB 5: 漫剧发布配置 */}
          {tab === "manju" ? (
            <form
              className="overflow-hidden rounded-2xl border border-line bg-white"
              onSubmit={(event) => {
                event.preventDefault();
                void submitManjuPrompt();
              }}
            >
              <div className="flex flex-wrap items-start justify-between gap-4 border-b border-line/70 px-6 py-5">
                <div>
                  <h2 className="text-base font-bold text-ink">漫剧发布配置</h2>
                  <p className="mt-1 text-xs leading-5 text-ink/55">
                    配置「内容发布 · AI 自动发布」所使用的云盘配图目录与豆包文案生成提示词。
                  </p>
                </div>
                {manjuDirty ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1 text-xs font-semibold text-amber-800 ring-1 ring-inset ring-amber-200">
                    <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                    有未保存的更改
                  </span>
                ) : null}
              </div>

              <div className="space-y-6 p-6">
                {driveAccounts.length === 0 && !loading ? (
                  <NoDriveAccountsBanner onGoAccounts={() => switchTab("accounts")} />
                ) : null}

                {/* Block 1: Image Source */}
                <div className="rounded-xl border border-line bg-[#fafcfb] p-4 sm:p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-bold text-ink">自动配图网盘来源</h3>
                      <p className="mt-0.5 text-xs text-ink/55">
                        发帖时按「配图根目录 / 资源编号」匹配同名子文件夹（如 <code className="rounded bg-muted px-1 py-0.5 text-[11px]">/漫剧图/001/</code>）随机取图。
                      </p>
                    </div>
                  </div>
                  <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
                    <label className="block">
                      <span className="text-xs font-semibold text-ink/70">配图网盘账号</span>
                      <select
                        className="mt-1.5 h-10 w-full rounded-xl border border-line bg-white px-3 text-sm font-medium text-ink outline-none focus:border-primary"
                        value={manjuImage.account_id === "" ? "" : String(manjuImage.account_id)}
                        disabled={loading}
                        onChange={(event) => {
                          const nextId = event.target.value ? Number(event.target.value) : "";
                          setManjuImage({
                            account_id: nextId,
                            directory: "/",
                            label: "",
                            trail: [{ name: "根目录", path: "/" }],
                          });
                        }}
                      >
                        <option value="">请选择网盘账号</option>
                        {driveAccounts.map((account) => (
                          <option key={account.id} value={account.id}>
                            {providerLabel(account.provider)} · {account.nickname || account.id}
                          </option>
                        ))}
                      </select>
                    </label>

                    <div>
                      <span className="text-xs font-semibold text-ink/70">配图根目录</span>
                      <div className="mt-1.5 flex items-center gap-2">
                        <input
                          className="h-10 min-w-0 flex-1 rounded-xl border border-line bg-white px-3 text-sm text-ink/80 outline-none"
                          readOnly
                          value={
                            manjuImage.label.trim() ||
                            (manjuImage.directory === "/"
                              ? "未选择目录"
                              : usesFileId(manjuSelectedAccount?.provider)
                                ? manjuImage.trail.map((item) => item.name).join(" / ") || manjuImage.directory
                                : manjuImage.directory)
                          }
                          aria-label="配图根目录"
                        />
                        <button
                          type="button"
                          className="btn btn-secondary h-10 shrink-0 px-3.5 text-xs"
                          disabled={loading || manjuImage.account_id === ""}
                          onClick={() => setPicking({ kind: "manju" })}
                        >
                          选择目录
                        </button>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Block 2: Prompt Editor */}
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <label htmlFor="manju-prompt-editor" className="text-sm font-bold text-ink">
                        AI 文案提示词
                      </label>
                      <p className="mt-0.5 text-xs text-ink/55">
                        用于指导豆包大模型生成微博与贴吧推荐文案。贴吧目标吧请在「内容发布」页直接选择。
                      </p>
                    </div>
                    <span className="rounded-full bg-muted px-2.5 py-1 text-[11px] font-semibold text-ink/60 tabular-nums">
                      {manjuPrompt.length} 字
                    </span>
                  </div>
                  <textarea
                    id="manju-prompt-editor"
                    className="mt-3 min-h-[320px] w-full rounded-xl border border-line bg-[#fafcfb] px-4 py-3 text-sm leading-6 text-ink outline-none transition-colors focus:border-primary focus:bg-white"
                    value={manjuPrompt}
                    disabled={loading}
                    aria-label="漫剧文案提示词"
                    placeholder="输入 AI 生成漫剧推荐文案的系统提示词…"
                    onChange={(event) => setManjuPrompt(event.target.value)}
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line/70 bg-[#fafcfb] px-6 py-4">
                <p className="text-xs text-ink/50">保存后将立即应用于下次 AI 自动生成文案与配图任务。</p>
                <div className="flex items-center gap-2.5">
                  {manjuDirty ? (
                    <button
                      type="button"
                      disabled={manjuPending}
                      onClick={() => {
                        setManjuPrompt(savedManjuSnapshot.prompt);
                        setManjuImage(savedManjuSnapshot.image);
                      }}
                      className="btn btn-secondary h-9 px-4 text-xs"
                    >
                      还原更改
                    </button>
                  ) : null}
                  <button
                    type="submit"
                    className="btn btn-primary h-9 px-5 text-xs"
                    disabled={manjuPending || loading}
                  >
                    {manjuPending ? "正在保存…" : "保存配置"}
                  </button>
                </div>
              </div>
            </form>
          ) : null}
        </div>
      </div>

      {picking && pickingAccount && pickingRow ? (
        <FolderPicker
          accountId={pickingAccount.id}
          initialPath={pickingRow.directory || "/"}
          initialTrail={usesFileId(pickingAccount.provider) ? pickingRow.trail : undefined}
          onCancel={() => setPicking(null)}
          onConfirm={(path, trail) => {
            const label = trail.map((item) => item.name).join(" / ");
            if (picking.kind === "manju") {
              setManjuImage((current) => ({
                ...current,
                directory: path,
                label: current.label.trim() ? current.label : label,
                trail,
              }));
              setPicking(null);
              return;
            }
            const apply = (rows: DraftSource[]) =>
              rows.map((row, i) =>
                i === picking.index
                  ? {
                      ...row,
                      directory: path,
                      label: row.label.trim() ? row.label : label,
                      trail,
                    }
                  : row,
              );
            if (picking.kind === "linked") {
              const groupIndex = picking.group;
              setLinkedGroups((groups) =>
                groups.map((rows, i) => (i === groupIndex ? apply(rows) : rows)),
              );
            } else {
              setSources(apply);
            }
            setPicking(null);
          }}
          onCreated={() => undefined}
        />
      ) : null}
    </div>
  );
}
