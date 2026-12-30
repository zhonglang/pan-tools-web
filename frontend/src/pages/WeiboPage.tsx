import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type TiebaAccount, type User, type WeiboAccount } from "../api";
import ClearableSelect from "../components/ClearableSelect";
import PageHeader from "../components/PageHeader";
import UpgradeContact from "../components/UpgradeContact";
import WeiboAutoPublishPanel from "../components/WeiboAutoPublishPanel";

function statusLabel(status: string) {
  if (status === "valid") return "有效";
  if (status === "expired") return "已过期";
  return status;
}

function loginHint(status: string, nickname: string | null) {
  if (status === "scanned") return "扫码成功，请在手机上点确认";
  if (status === "ready") return nickname ? `已登录：${nickname}` : "登录成功";
  if (status === "expired") return "二维码已过期，请关闭后重试";
  return "请用微博 App 扫一扫";
}

type PublishMode = "auto" | "manual" | "schedule";
type AccountTab = "weibo" | "tieba";

function AccountAvatar({ src, fallback }: { src: string | null; fallback: string }) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    return (
      <div className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-muted text-xs font-medium text-ink/55">
        {fallback}
      </div>
    );
  }
  return (
    <img
      src={src}
      alt=""
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className="h-8 w-8 shrink-0 rounded-full object-cover"
    />
  );
}

function WeiboLoginDialog({
  accountId,
  onClose,
  onDone,
}: {
  accountId?: number;
  onClose: () => void;
  onDone: () => void;
}) {
  const [sessionId, setSessionId] = useState("");
  const [status, setStatus] = useState("waiting");
  const [nickname, setNickname] = useState<string | null>(null);
  const [error, setError] = useState("");
  const sessionRef = useRef<string | null>(null);

  useEffect(() => {
    let stopped = false;
    let timer = 0;

    async function tick(id: string) {
      if (stopped) return;
      try {
        const row = await api.weiboLoginStatus(id);
        if (stopped) return;
        setStatus(row.status);
        setNickname(row.nickname);
        if (row.status === "ready") {
          onDone();
          return;
        }
        if (row.status === "expired") return;
        timer = window.setTimeout(() => void tick(id), 2000);
      } catch (caught) {
        if (!stopped) setError(caught instanceof Error ? caught.message : "扫码失败");
      }
    }

    api
      .weiboStartLogin(accountId)
      .then((started) => {
        if (stopped) return;
        sessionRef.current = started.id;
        setSessionId(started.id);
        setStatus(started.status);
        void tick(started.id);
      })
      .catch((caught: Error) => {
        if (!stopped) setError(caught.message);
      });

    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
    // 仅在打开弹层 / 切换重绑账号时发起一次扫码
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId]);

  return (
    <div
      className="fixed inset-0 z-50 grid place-items-center bg-ink/45 px-4 backdrop-blur-[2px]"
      role="presentation"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="weibo-login-title"
        className="w-full max-w-md rounded-2xl border border-line bg-white p-6"
        onClick={(event) => event.stopPropagation()}
      >
        <h2 id="weibo-login-title" className="text-xl font-semibold">
          扫码绑定微博
        </h2>
        <p className="mt-2 text-sm leading-6 text-ink/65">{loginHint(status, nickname)}</p>
        {sessionId && status !== "ready" && status !== "expired" ? (
          <div className="mt-5 flex flex-col items-center gap-3">
            <div className="w-fit rounded-2xl border border-line bg-white p-4">
              <img
                src={`/api/weibo/login/${sessionId}/qrcode`}
                alt="微博登录二维码"
                className="h-52 w-52 bg-white object-contain"
              />
            </div>
            <a
              href={`/api/weibo/login/${sessionId}/qrcode`}
              download="weibo-qrcode.png"
              className="inline-flex h-8 items-center rounded-lg border border-line bg-white px-3 text-xs font-semibold text-primary-dark hover:border-primary"
            >
              保存二维码图片
            </a>
          </div>
        ) : null}
        {status === "waiting" || status === "scanned" ? (
          <p className="mt-3 rounded-xl bg-[#f8fafc] px-3.5 py-2.5 text-xs leading-5 text-ink/65">
            请用微博 App 扫一扫完成登录。手机单机使用时可保存或长按二维码至相册，在微博 App 扫一扫中选择相册识别。
          </p>
        ) : null}
        {error ? <p className="alert mt-4">{error}</p> : null}
        <div className="mt-6 flex justify-end">
          <button type="button" onClick={onClose} className="btn btn-secondary">
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}

function tiebaLoginHint(status: string, nickname: string | null) {
  if (status === "scanned") return "扫码成功，请在手机上点确认";
  if (status === "ready") return nickname ? `已登录：${nickname}` : "登录成功";
  if (status === "expired") return "二维码已过期，请关闭后重试";
  return "请用百度 App 或百度网盘 App 扫一扫";
}

function TiebaLoginDialog({
  accountId,
  onClose,
  onDone,
}: {
  accountId?: number;
  onClose: () => void;
  onDone: () => void;
}) {
  const [sessionId, setSessionId] = useState("");
  const [status, setStatus] = useState("waiting");
  const [nickname, setNickname] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let stopped = false;
    let timer = 0;

    async function tick(id: string) {
      if (stopped) return;
      try {
        const row = await api.tiebaLoginStatus(id);
        if (stopped) return;
        setStatus(row.status);
        setNickname(row.nickname);
        if (row.status === "ready") {
          onDone();
          return;
        }
        if (row.status === "expired") return;
        timer = window.setTimeout(() => void tick(id), 2000);
      } catch (caught) {
        if (!stopped) setError(caught instanceof Error ? caught.message : "扫码失败");
      }
    }

    api
      .startTiebaLogin(accountId)
      .then((started) => {
        if (stopped) return;
        setSessionId(started.id);
        setStatus(started.status);
        void tick(started.id);
      })
      .catch((caught: Error) => {
        if (!stopped) setError(caught.message);
      });

    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountId]);

  return (
    <div
      className="fixed inset-0 z-50 grid place-items-center bg-ink/45 px-4 backdrop-blur-[2px]"
      role="presentation"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="tieba-login-title"
        className="w-full max-w-md rounded-2xl border border-line bg-white p-6"
        onClick={(event) => event.stopPropagation()}
      >
        <h2 id="tieba-login-title" className="text-xl font-semibold">
          扫码绑定贴吧
        </h2>
        <p className="mt-2 text-sm leading-6 text-ink/65">{tiebaLoginHint(status, nickname)}</p>
        {sessionId && status !== "ready" && status !== "expired" ? (
          <div className="mt-5 flex flex-col items-center gap-3">
            <div className="w-fit rounded-2xl border border-line bg-white p-4">
              <img
                src={`/api/tieba/login/${sessionId}/qrcode`}
                alt="贴吧登录二维码"
                className="h-52 w-52 bg-white object-contain"
              />
            </div>
            <a
              href={`/api/tieba/login/${sessionId}/qrcode`}
              download="tieba-qrcode.png"
              className="inline-flex h-8 items-center rounded-lg border border-line bg-white px-3 text-xs font-semibold text-primary-dark hover:border-primary"
            >
              保存二维码图片
            </a>
          </div>
        ) : null}
        {status === "waiting" || status === "scanned" ? (
          <p className="mt-3 rounded-xl bg-[#f8fafc] px-3.5 py-2.5 text-xs leading-5 text-ink/65">
            请用百度 App / 百度网盘 App 扫一扫并确认。手机单机使用时可保存或长按二维码至相册，再从相册扫码。
          </p>
        ) : null}
        {error ? <p className="alert mt-4">{error}</p> : null}
        <div className="mt-6 flex justify-end">
          <button type="button" onClick={onClose} className="btn btn-secondary">
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}

export default function WeiboPage({ user }: { user: User }) {
  const navigate = useNavigate();

  // Accounts & modals
  const [accounts, setAccounts] = useState<WeiboAccount[]>([]);
  const [tiebaAccounts, setTiebaAccounts] = useState<TiebaAccount[]>([]);
  const [manjuCodes, setManjuCodes] = useState<{ code: string; name: string }[]>([]);
  const [manjuCodesConfigured, setManjuCodesConfigured] = useState(true);
  const [manjuCodesError, setManjuCodesError] = useState("");
  const [loading, setLoading] = useState(true);
  const [checkingId, setCheckingId] = useState<number | null>(null);
  const [checkingTiebaId, setCheckingTiebaId] = useState<number | null>(null);
  const [loginFor, setLoginFor] = useState<{ accountId?: number } | null>(null);
  const [tiebaBindFor, setTiebaBindFor] = useState<{ accountId?: number } | null>(null);
  const [accountTab, setAccountTab] = useState<AccountTab>("weibo");
  const [accountsOpen, setAccountsOpen] = useState(false);

  // Unified publishing mode & target platforms
  const [publishMode, setPublishMode] = useState<PublishMode>("auto");
  const [publishWeibo, setPublishWeibo] = useState(true);
  const [publishTieba, setPublishTieba] = useState(false);
  const [weiboSelected, setWeiboSelected] = useState<Set<number>>(() => new Set());
  const [tiebaAccountId, setTiebaAccountId] = useState<number | "">("");
  const [tiebaForum, setTiebaForum] = useState("");
  const [tiebaForums, setTiebaForums] = useState<{ name: string; fid: string }[]>([]);
  const [tiebaForumsLoading, setTiebaForumsLoading] = useState(false);

  // Auto publish state
  const [autoTitle, setAutoTitle] = useState("");
  const [autoCode, setAutoCode] = useState("");
  const [autoComment, setAutoComment] = useState(true);
  const [previewWeiboTexts, setPreviewWeiboTexts] = useState<string[]>([]);
  const [previewTieba, setPreviewTieba] = useState<{ title: string; body: string } | null>(null);
  const [autoBusy, setAutoBusy] = useState(false);

  // Manual publish state
  const [manualWeiboText, setManualWeiboText] = useState("");
  const [manualTiebaTitle, setManualTiebaTitle] = useState("");
  const [manualTiebaBody, setManualTiebaBody] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [previews, setPreviews] = useState<string[]>([]);
  const [manualSending, setManualSending] = useState(false);

  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const validWeiboAccounts = useMemo(
    () => accounts.filter((row) => row.status === "valid"),
    [accounts],
  );
  const validTiebaAccounts = useMemo(
    () => tiebaAccounts.filter((row) => row.status === "valid"),
    [tiebaAccounts],
  );
  const chosenWeiboAccounts = useMemo(
    () => validWeiboAccounts.filter((row) => weiboSelected.has(row.id)),
    [validWeiboAccounts, weiboSelected],
  );

  const manjuCodeOptions = useMemo(
    () =>
      manjuCodes.map((item) => ({
        value: item.code,
        label: item.name.trim() ? `${item.code} · ${item.name}` : item.code,
      })),
    [manjuCodes],
  );

  async function load() {
    const [rows, tiebaRows, codesResult] = await Promise.all([
      api.weiboAccounts(),
      api.tiebaPostAccounts().catch(() => [] as TiebaAccount[]),
      api
        .weiboManjuCodes()
        .then((res) => ({ ok: true as const, data: res }))
        .catch((caught: unknown) => ({
          ok: false as const,
          message: caught instanceof Error ? caught.message : "配图目录读取失败",
        })),
    ]);
    setAccounts(rows);
    setTiebaAccounts(tiebaRows);
    if (codesResult.ok) {
      setManjuCodesConfigured(codesResult.data.configured);
      setManjuCodes(codesResult.data.codes);
      setManjuCodesError("");
    } else {
      setManjuCodesConfigured(true);
      setManjuCodes([]);
      setManjuCodesError(codesResult.message);
    }
    setTiebaAccountId((current) => {
      const valid = tiebaRows.filter((row) => row.status === "valid");
      if (current !== "" && valid.some((row) => row.id === current)) return current;
      return valid[0]?.id ?? "";
    });
    setWeiboSelected((current) => {
      const next = new Set<number>();
      for (const row of rows) {
        if (row.status === "valid" && current.has(row.id)) next.add(row.id);
      }
      return next;
    });
  }

  useEffect(() => {
    if (!user.paid_features) {
      setLoading(false);
      return;
    }
    load()
      .catch((caught: Error) => setError(caught.message))
      .finally(() => setLoading(false));
  }, [user.paid_features]);

  useEffect(() => {
    if (!publishTieba || tiebaAccountId === "") {
      setTiebaForums([]);
      setTiebaForum("");
      setTiebaForumsLoading(false);
      return;
    }
    let cancelled = false;
    setTiebaForumsLoading(true);
    setTiebaForum("");
    setTiebaForums([]);
    api
      .tiebaAccountForums(Number(tiebaAccountId))
      .then((result) => {
        if (cancelled) return;
        const forums = result.forums || [];
        setTiebaForums(forums);
        setTiebaForum(forums[0]?.name || "");
      })
      .catch((caught: Error) => {
        if (cancelled) return;
        setTiebaForums([]);
        setTiebaForum("");
        setError(caught.message || "读取关注贴吧失败");
      })
      .finally(() => {
        if (!cancelled) setTiebaForumsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [publishTieba, tiebaAccountId]);

  useEffect(() => {
    const urls = files.map((file) => URL.createObjectURL(file));
    setPreviews(urls);
    return () => {
      for (const url of urls) URL.revokeObjectURL(url);
    };
  }, [files]);

  function switchMode(next: PublishMode) {
    setPublishMode(next);
    setError("");
    setNotice("");
  }

  function toggleWeiboAccount(id: number) {
    setWeiboSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAllWeiboAccounts() {
    if (chosenWeiboAccounts.length === validWeiboAccounts.length) {
      setWeiboSelected(new Set());
    } else {
      setWeiboSelected(new Set(validWeiboAccounts.map((row) => row.id)));
    }
  }

  function onPickFiles(list: FileList | null) {
    if (!list) return;
    setFiles((current) => [...current, ...Array.from(list)].slice(0, 9));
  }

  function removeFileAt(index: number) {
    setFiles((current) => current.filter((_, idx) => idx !== index));
  }

  async function unbind(account: WeiboAccount) {
    if (!window.confirm(`确定解绑「${account.screen_name}」？`)) return;
    setError("");
    try {
      await api.unbindWeiboAccount(account.id);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "解绑失败");
    }
  }

  async function check(account: WeiboAccount) {
    setCheckingId(account.id);
    setError("");
    setNotice("");
    try {
      await api.checkWeiboAccount(account.id);
      setNotice(`「${account.screen_name}」状态正常`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "检测失败");
      await load().catch(() => undefined);
    } finally {
      setCheckingId(null);
    }
  }

  async function unbindTieba(account: TiebaAccount) {
    if (!window.confirm(`确定解绑贴吧「${account.screen_name || account.tieba_uid}」？`)) return;
    setError("");
    try {
      await api.unbindTiebaPostAccount(account.id);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "解绑失败");
    }
  }

  async function checkTieba(account: TiebaAccount) {
    setCheckingTiebaId(account.id);
    setError("");
    setNotice("");
    try {
      await api.checkTiebaPostAccount(account.id);
      setNotice(`贴吧「${account.screen_name || account.tieba_uid}」状态正常`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "检测失败");
      await load().catch(() => undefined);
    } finally {
      setCheckingTiebaId(null);
    }
  }

  function validateTargets(): string | null {
    if (!publishWeibo && !publishTieba) {
      return "请至少选择一个发布平台（微博或贴吧）";
    }
    if (publishWeibo && chosenWeiboAccounts.length === 0) {
      return "请选择至少一个有效的微博账号";
    }
    if (publishTieba) {
      if (tiebaAccountId === "") return "请选择贴吧发帖账号";
      if (!tiebaForum.trim()) {
        return tiebaForumsLoading ? "正在加载关注贴吧，请稍候" : "请选择要发送的目标贴吧";
      }
    }
    return null;
  }

  async function generatePreview() {
    if (!autoTitle.trim()) {
      setError("请填写漫剧更新标题");
      return;
    }
    const targetError = validateTargets();
    if (targetError) {
      setError(targetError);
      return;
    }
    setAutoBusy(true);
    setError("");
    setNotice("");
    try {
      const count = publishWeibo ? chosenWeiboAccounts.length : 1;
      const result = await api.generateWeiboManju(autoTitle.trim(), count);
      setPreviewWeiboTexts(publishWeibo ? result.weibo_texts : []);
      setPreviewTieba(result.tieba);
      setNotice("文案预览已生成，可编辑后点击「按当前文案发布」");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "生成失败");
    } finally {
      setAutoBusy(false);
    }
  }

  async function submitAuto(usePreview: boolean) {
    if (!autoTitle.trim()) {
      setError("请填写漫剧更新标题");
      return;
    }
    const targetError = validateTargets();
    if (targetError) {
      setError(targetError);
      return;
    }
    const weiboIds = publishWeibo ? chosenWeiboAccounts.map((row) => row.id) : [];
    if (usePreview) {
      if (publishWeibo) {
        if (previewWeiboTexts.length !== weiboIds.length) {
          setError("微博预览文案条数与已选账号数不一致，请重新生成预览");
          return;
        }
        if (previewWeiboTexts.some((item) => !item.trim())) {
          setError("微博文案不能为空");
          return;
        }
      }
      if (publishTieba) {
        if (!previewTieba?.title.trim() || !previewTieba?.body.trim()) {
          setError("请填写完整的贴吧标题和正文");
          return;
        }
      }
    }
    setAutoBusy(true);
    setError("");
    try {
      const job = await api.createWeiboManjuPost({
        title: autoTitle.trim(),
        code: autoCode.trim() || undefined,
        account_ids: weiboIds,
        weibo_texts:
          usePreview && publishWeibo ? previewWeiboTexts.map((item) => item.trim()) : undefined,
        tieba:
          usePreview && previewTieba
            ? { title: previewTieba.title.trim(), body: previewTieba.body.trim() }
            : undefined,
        auto_comment: autoComment,
        auto_tieba: publishTieba,
        tieba_forum: publishTieba ? tiebaForum.trim() : undefined,
        tieba_account_id: publishTieba ? Number(tiebaAccountId) : undefined,
      });
      navigate(`/jobs/${job.id}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "发送失败");
      setAutoBusy(false);
    }
  }

  async function submitManual() {
    const targetError = validateTargets();
    if (targetError) {
      setError(targetError);
      return;
    }
    const weiboIds = publishWeibo ? chosenWeiboAccounts.map((row) => row.id) : [];
    if (publishWeibo && !manualWeiboText.trim() && files.length === 0) {
      setError("发布微博需要填写文案或添加图片");
      return;
    }
    if (publishTieba) {
      if (!manualTiebaTitle.trim()) {
        setError("请填写贴吧标题");
        return;
      }
      const effectiveBody = manualTiebaBody.trim() || (publishWeibo ? manualWeiboText.trim() : "");
      if (!effectiveBody && files.length === 0) {
        setError("请填写贴吧正文或添加图片");
        return;
      }
    }
    setManualSending(true);
    setError("");
    try {
      const job = await api.createWeiboPost(
        weiboIds,
        publishWeibo ? manualWeiboText : "",
        files,
        publishTieba
          ? {
              publish: true,
              accountId: Number(tiebaAccountId),
              forum: tiebaForum.trim(),
              title: manualTiebaTitle.trim(),
              body: manualTiebaBody.trim() || (publishWeibo ? manualWeiboText.trim() : ""),
            }
          : undefined,
      );
      navigate(`/jobs/${job.id}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "发送失败");
      setManualSending(false);
    }
  }

  const targetSummary = useMemo(() => {
    const parts: string[] = [];
    if (publishWeibo) {
      parts.push(
        chosenWeiboAccounts.length > 0 ? `微博(${chosenWeiboAccounts.length})` : "微博(未选账号)",
      );
    }
    if (publishTieba) {
      parts.push(tiebaForum ? `贴吧「${tiebaForum}」` : "贴吧");
    }
    return parts.length > 0 ? parts.join(" + ") : "未选择平台";
  }, [publishWeibo, publishTieba, chosenWeiboAccounts.length, tiebaForum]);

  const canUsePreview =
    (publishWeibo ? previewWeiboTexts.length === chosenWeiboAccounts.length && previewWeiboTexts.length > 0 : true) &&
    (publishTieba ? Boolean(previewTieba?.title.trim() && previewTieba?.body.trim()) : true) &&
    (publishWeibo || publishTieba) &&
    (previewWeiboTexts.length > 0 || Boolean(previewTieba));

  const accountCountLabel = loading
    ? "加载中"
    : `微博 ${accounts.length} · 贴吧 ${tiebaAccounts.length}`;

  const accountTabs = (
    <div className="flex gap-1 rounded-xl bg-muted p-1" role="tablist" aria-label="账号类型">
      <button
        type="button"
        role="tab"
        aria-selected={accountTab === "weibo"}
        className={`h-8 flex-1 rounded-lg px-2 text-xs font-medium transition ${
          accountTab === "weibo" ? "bg-white text-ink shadow-xs" : "text-ink/55 hover:text-ink"
        }`}
        onClick={() => setAccountTab("weibo")}
      >
        微博 ({accounts.length})
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={accountTab === "tieba"}
        className={`h-8 flex-1 rounded-lg px-2 text-xs font-medium transition ${
          accountTab === "tieba" ? "bg-white text-ink shadow-xs" : "text-ink/55 hover:text-ink"
        }`}
        onClick={() => setAccountTab("tieba")}
      >
        贴吧 ({tiebaAccounts.length})
      </button>
    </div>
  );

  const accountPanel = (
    <>
      {loading ? <p className="text-sm text-ink/50">正在加载</p> : null}
      {accountTab === "weibo" ? (
        <div className="space-y-2" role="tabpanel" aria-label="微博账号">
          {!loading && accounts.length === 0 ? (
            <p className="py-4 text-center text-xs text-ink/45">暂无微博账号，点击上方「+ 绑定微博」添加</p>
          ) : null}
          {accounts.map((account) => (
            <article key={account.id} className="rounded-xl border border-line/80 bg-[#fafdfc] px-3 py-2.5">
              <div className="flex items-center gap-2.5">
                <AccountAvatar src={account.avatar_url} fallback="微" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-ink">{account.screen_name}</p>
                  <p className="mt-0.5 flex items-center gap-1.5 text-xs text-ink/55">
                    <span
                      className={`inline-block h-1.5 w-1.5 rounded-full ${
                        account.status === "valid" ? "bg-emerald-500" : "bg-amber-500"
                      }`}
                    />
                    {statusLabel(account.status)}
                  </p>
                </div>
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                <button
                  type="button"
                  className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                  disabled={checkingId === account.id}
                  onClick={() => void check(account)}
                >
                  {checkingId === account.id ? "检测中" : "检测"}
                </button>
                {account.status === "expired" ? (
                  <button
                    type="button"
                    className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                    onClick={() => setLoginFor({ accountId: account.id })}
                  >
                    重扫
                  </button>
                ) : null}
                <button
                  type="button"
                  className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                  onClick={() => void unbind(account)}
                >
                  解绑
                </button>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <div className="space-y-2" role="tabpanel" aria-label="贴吧账号">
          {!loading && tiebaAccounts.length === 0 ? (
            <p className="py-4 text-center text-xs text-ink/45">暂无贴吧账号，点击上方「+ 绑定贴吧」添加</p>
          ) : null}
          {tiebaAccounts.map((account) => (
            <article key={`tieba-${account.id}`} className="rounded-xl border border-line/80 bg-[#fafdfc] px-3 py-2.5">
              <div className="flex items-center gap-2.5">
                <AccountAvatar src={account.avatar_url} fallback="吧" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-ink">{account.screen_name || account.tieba_uid}</p>
                  <p className="mt-0.5 flex items-center gap-1.5 text-xs text-ink/55">
                    <span
                      className={`inline-block h-1.5 w-1.5 rounded-full ${
                        account.status === "valid" ? "bg-emerald-500" : "bg-amber-500"
                      }`}
                    />
                    {statusLabel(account.status)}
                  </p>
                </div>
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                <button
                  type="button"
                  className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                  disabled={checkingTiebaId === account.id}
                  onClick={() => void checkTieba(account)}
                >
                  {checkingTiebaId === account.id ? "检测中" : "检测"}
                </button>
                {account.status === "expired" ? (
                  <button
                    type="button"
                    className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                    onClick={() => setTiebaBindFor({ accountId: account.id })}
                  >
                    重绑
                  </button>
                ) : null}
                <button
                  type="button"
                  className="btn btn-secondary !h-7 !rounded-lg !px-2.5 !text-xs !font-medium"
                  onClick={() => void unbindTieba(account)}
                >
                  解绑
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </>
  );

  if (!user.paid_features) {
    return (
      <div>
        <PageHeader title="内容发布" description="该功能仅对付费会员开放。" />
        <UpgradeContact email={user.email} />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title="内容发布"
        description="支持单发微博、单发贴吧或双平台同步发布，兼容 AI 自动生成与手动编辑。"
      />

      <div className="grid gap-4 xl:grid-cols-[268px_minmax(0,1fr)] xl:items-start">
        {/* 移动端 / 窄屏：折叠账号栏 */}
        <section className="rounded-2xl border border-line bg-white xl:hidden">
          <div className="flex items-center justify-between gap-2 px-4 py-3">
            <button
              type="button"
              className="flex min-w-0 flex-1 items-center justify-between text-left"
              aria-expanded={accountsOpen}
              onClick={() => setAccountsOpen((open) => !open)}
            >
              <span className="text-sm font-semibold">
                已绑定账号
                <span className="ml-2 font-normal text-ink/45">{accountCountLabel}</span>
              </span>
              <span className="mr-2 text-xs text-ink/45">{accountsOpen ? "收起" : "展开管理"}</span>
            </button>
            <button
              type="button"
              className="inline-flex h-7 shrink-0 items-center rounded-lg bg-primary px-2.5 text-xs font-medium text-white transition hover:bg-primary-dark"
              onClick={() => (accountTab === "tieba" ? setTiebaBindFor({}) : setLoginFor({}))}
            >
              {accountTab === "tieba" ? "+ 绑定贴吧" : "+ 绑定微博"}
            </button>
          </div>
          {accountsOpen ? (
            <div className="border-t border-line px-4 py-3">
              {accountTabs}
              <div className="mt-3 max-h-[40vh] space-y-2 overflow-y-auto">{accountPanel}</div>
            </div>
          ) : null}
        </section>

        {/* 宽屏：左侧固定账号栏 */}
        <aside className="sticky top-4 hidden max-h-[calc(100dvh-6rem)] flex-col overflow-hidden rounded-2xl border border-line bg-white xl:flex">
          <div className="shrink-0 space-y-3 border-b border-line px-4 py-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold">已绑定账号</h2>
                <p className="mt-0.5 text-xs text-ink/45">{accountCountLabel}</p>
              </div>
              <button
                type="button"
                className="inline-flex h-7 shrink-0 items-center rounded-lg bg-primary px-2.5 text-xs font-medium text-white transition hover:bg-primary-dark"
                onClick={() => (accountTab === "tieba" ? setTiebaBindFor({}) : setLoginFor({}))}
              >
                {accountTab === "tieba" ? "+ 绑定贴吧" : "+ 绑定微博"}
              </button>
            </div>
            {accountTabs}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">{accountPanel}</div>
        </aside>

        {/* 右侧：统一发布工作台 */}
        <div className="min-w-0 space-y-4">
          {/* 发布模式切换 */}
          <div className="grid grid-cols-1 gap-2 rounded-2xl border border-line bg-white p-1.5 sm:grid-cols-3" role="tablist" aria-label="发布模式">
            <button
              type="button"
              role="tab"
              aria-selected={publishMode === "auto"}
              onClick={() => switchMode("auto")}
              className={`rounded-xl px-4 py-2.5 text-left transition ${
                publishMode === "auto"
                  ? "bg-ink text-white shadow-xs"
                  : "text-ink/70 hover:bg-muted/70 hover:text-ink"
              }`}
            >
              <div className="text-sm font-semibold">AI 自动发布</div>
              <div className={`mt-0.5 text-xs ${publishMode === "auto" ? "text-white/75" : "text-ink/45"}`}>
                自动生成文案 · 云盘按编号抽图 · 自动评论
              </div>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={publishMode === "manual"}
              onClick={() => switchMode("manual")}
              className={`rounded-xl px-4 py-2.5 text-left transition ${
                publishMode === "manual"
                  ? "bg-ink text-white shadow-xs"
                  : "text-ink/70 hover:bg-muted/70 hover:text-ink"
              }`}
            >
              <div className="text-sm font-semibold">手动发布</div>
              <div className={`mt-0.5 text-xs ${publishMode === "manual" ? "text-white/75" : "text-ink/45"}`}>
                自定义文案与本地图片 · 支持单平台或双平台同步
              </div>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={publishMode === "schedule"}
              onClick={() => switchMode("schedule")}
              className={`rounded-xl px-4 py-2.5 text-left transition ${
                publishMode === "schedule"
                  ? "bg-ink text-white shadow-xs"
                  : "text-ink/70 hover:bg-muted/70 hover:text-ink"
              }`}
            >
              <div className="text-sm font-semibold">定时自动发布</div>
              <div className={`mt-0.5 text-xs ${publishMode === "schedule" ? "text-white/75" : "text-ink/45"}`}>
                每小时扫描今日更新 · 多资源间隔 10 分钟
              </div>
            </button>
          </div>

          {error ? <p className="alert">{error}</p> : null}
          {notice ? (
            <p className="rounded-xl border border-line bg-white px-4 py-3 text-sm text-ink/75">{notice}</p>
          ) : null}

          {publishMode === "schedule" ? (
            <WeiboAutoPublishPanel
              weiboAccounts={accounts}
              tiebaAccounts={tiebaAccounts}
              accountsLoading={loading}
              onError={setError}
              onNotice={setNotice}
            />
          ) : (
            <>
          {/* 步骤 1：发布平台与账号选择 */}
          <section className="rounded-2xl border border-line bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-ink">1. 选择发布平台与账号</h2>
                <p className="mt-0.5 text-xs text-ink/50">可单选微博、单选贴吧，或同时勾选两个平台一次发布</p>
              </div>
              <span className="rounded-full bg-muted px-3 py-1 text-xs font-medium text-ink/75">
                目标：{targetSummary}
              </span>
            </div>

            <div className="mt-4 grid gap-3 md:grid-cols-2">
              {/* 微博平台卡片 */}
              <div
                className={`rounded-xl border p-4 transition ${
                  publishWeibo ? "border-primary bg-[#f0fdfa]/45" : "border-line/80 bg-[#fafbfc]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <label className="flex cursor-pointer items-center gap-2 text-sm font-semibold text-ink">
                    <input
                      type="checkbox"
                      className="h-4 w-4 rounded border-line accent-primary"
                      checked={publishWeibo}
                      onChange={(event) => {
                        setPublishWeibo(event.target.checked);
                        setError("");
                      }}
                    />
                    <span>发布到微博</span>
                  </label>
                  {publishWeibo && validWeiboAccounts.length > 0 ? (
                    <button
                      type="button"
                      onClick={toggleAllWeiboAccounts}
                      className="text-xs font-medium text-primary hover:underline"
                    >
                      {chosenWeiboAccounts.length === validWeiboAccounts.length ? "清空" : "全选"}
                    </button>
                  ) : null}
                </div>

                {publishWeibo ? (
                  <div className="mt-3">
                    <div className="flex flex-wrap gap-1.5">
                      {validWeiboAccounts.map((account) => {
                        const on = weiboSelected.has(account.id);
                        return (
                          <button
                            key={`target-wb-${account.id}`}
                            type="button"
                            onClick={() => toggleWeiboAccount(account.id)}
                            className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                              on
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
                  </div>
                ) : (
                  <p className="mt-2 text-xs text-ink/45">未启用微博发布</p>
                )}
              </div>

              {/* 贴吧平台卡片 */}
              <div
                className={`rounded-xl border p-4 transition ${
                  publishTieba ? "border-primary bg-[#f0fdfa]/45" : "border-line/80 bg-[#fafbfc]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <label className="flex cursor-pointer items-center gap-2 text-sm font-semibold text-ink">
                    <input
                      type="checkbox"
                      className="h-4 w-4 rounded border-line accent-primary"
                      checked={publishTieba}
                      onChange={(event) => {
                        setPublishTieba(event.target.checked);
                        setError("");
                      }}
                    />
                    <span>发布到贴吧</span>
                  </label>
                  {publishTieba && tiebaForum ? (
                    <span className="max-w-[9rem] truncate text-xs text-primary-dark">{tiebaForum}</span>
                  ) : null}
                </div>

                {publishTieba ? (
                  <div className="mt-3 space-y-2.5">
                    <div className="flex flex-wrap gap-1.5">
                      {validTiebaAccounts.map((account) => {
                        const on = tiebaAccountId === account.id;
                        return (
                          <button
                            key={`target-tb-${account.id}`}
                            type="button"
                            onClick={() => setTiebaAccountId(account.id)}
                            className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                              on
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
                        aria-label="目标贴吧"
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
                ) : (
                  <p className="mt-2 text-xs text-ink/45">未启用贴吧发布</p>
                )}
              </div>
            </div>
          </section>

          {/* 步骤 2：内容编辑区（按模式切换） */}
          {publishMode === "auto" ? (
            <section className="rounded-2xl border border-line bg-white p-5" role="tabpanel">
              <h2 className="text-sm font-semibold text-ink">2. 自动发布配置</h2>
              <p className="mt-0.5 text-xs text-ink/50">
                填写漫剧更新标题与可选编号，系统按已选平台自动生成差异化文案；选编号时自动从网盘目录抽图。
              </p>

              <div className="mt-4 grid gap-4 md:grid-cols-2">
                <label className="block text-sm">
                  <span className="font-medium text-ink">更新标题</span>
                  <input
                    className="mt-1.5 h-10 w-full rounded-xl border border-line px-3 text-sm outline-none focus:border-primary"
                    value={autoTitle}
                    placeholder="例如：朝朝入梦更新至90集"
                    onChange={(event) => setAutoTitle(event.target.value)}
                  />
                </label>

                <div className="block text-sm">
                  <span className="font-medium text-ink">资源编号（可选）</span>
                  <ClearableSelect
                    className="mt-1.5 w-full"
                    options={manjuCodeOptions}
                    value={autoCode.trim() ? autoCode : null}
                    onChange={(next) => setAutoCode(next ?? "")}
                    placeholder={
                      !manjuCodesConfigured
                        ? "未配置配图目录"
                        : manjuCodesError
                          ? "配图目录加载失败"
                          : manjuCodes.length === 0
                            ? "配图目录下暂无可用编号"
                            : "不选编号（不抽图、不评论）"
                    }
                    ariaLabel="资源编号"
                    searchable
                    searchPlaceholder="搜索编号或剧名"
                    triggerClassName="flex h-10 w-full cursor-pointer items-center gap-2 rounded-xl border bg-white px-3"
                  />
                  {!manjuCodesConfigured ? (
                    <p className="mt-1 text-xs text-ink/55">
                      请先在
                      <Link to="/settings?tab=manju" className="mx-1 font-medium text-primary-dark hover:underline">
                        系统配置 · 漫剧发布配置
                      </Link>
                      中设置配图目录。
                    </p>
                  ) : manjuCodesError ? (
                    <p className="mt-1 text-xs text-danger">{manjuCodesError}</p>
                  ) : null}
                </div>
              </div>

              <label className="mt-3.5 inline-flex cursor-pointer items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  className="h-4 w-4 rounded border-line accent-primary"
                  checked={autoComment}
                  onChange={(event) => setAutoComment(event.target.checked)}
                />
                <span>自动评论网盘链接（渡 / 跨 / 汛）</span>
                <span className="text-xs text-ink/45">选了资源编号时生效</span>
              </label>

              <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-line/60 pt-4">
                <button
                  type="button"
                  className="btn btn-secondary !h-10"
                  disabled={autoBusy}
                  onClick={() => void generatePreview()}
                >
                  {autoBusy ? "处理中…" : "生成文案预览"}
                </button>
                <div className="flex flex-wrap items-center gap-2">
                  {canUsePreview ? (
                    <button
                      type="button"
                      className="btn btn-secondary !h-10"
                      disabled={autoBusy}
                      onClick={() => void submitAuto(true)}
                    >
                      按当前文案发布
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn btn-primary !h-10"
                    disabled={autoBusy}
                    onClick={() => void submitAuto(false)}
                  >
                    {autoBusy ? "处理中…" : `生成并发布 · ${targetSummary}`}
                  </button>
                </div>
              </div>

              {/* 预览与微调区域 */}
              {(publishWeibo && previewWeiboTexts.length > 0) || (publishTieba && previewTieba) ? (
                <div className="mt-5 space-y-4 border-t border-dashed border-line pt-5">
                  {publishWeibo && previewWeiboTexts.length > 0 ? (
                    <div className="space-y-3">
                      <p className="text-sm font-semibold text-ink">微博文案预览（可直接编辑）</p>
                      <div className="grid gap-3 md:grid-cols-2">
                        {previewWeiboTexts.map((item, index) => (
                          <label key={`preview-wb-${index}`} className="block rounded-xl border border-line/80 bg-[#fafdfc] p-3 text-sm">
                            <span className="text-xs font-medium text-ink/60">
                              {chosenWeiboAccounts[index]?.screen_name || `微博账号 ${index + 1}`}
                            </span>
                            <textarea
                              className="mt-1.5 min-h-24 w-full rounded-lg border border-line bg-white px-2.5 py-2 text-sm outline-none focus:border-primary"
                              value={item}
                              onChange={(event) => {
                                const value = event.target.value;
                                setPreviewWeiboTexts((rows) => rows.map((row, i) => (i === index ? value : row)));
                              }}
                            />
                          </label>
                        ))}
                      </div>
                    </div>
                  ) : null}

                  {publishTieba && previewTieba ? (
                    <div className="space-y-3 rounded-xl border border-line/80 bg-[#f8fafc] p-4">
                      <p className="text-sm font-semibold text-ink">贴吧文案预览（可直接编辑）</p>
                      <label className="block text-sm">
                        <span className="text-xs font-medium text-ink/60">帖子标题</span>
                        <input
                          className="mt-1 h-10 w-full rounded-xl border border-line bg-white px-3 text-sm outline-none focus:border-primary"
                          value={previewTieba.title}
                          onChange={(event) =>
                            setPreviewTieba((current) =>
                              current ? { ...current, title: event.target.value } : current,
                            )
                          }
                        />
                      </label>
                      <label className="block text-sm">
                        <span className="text-xs font-medium text-ink/60">帖子正文</span>
                        <textarea
                          className="mt-1 min-h-28 w-full rounded-xl border border-line bg-white px-3 py-2 text-sm outline-none focus:border-primary"
                          value={previewTieba.body}
                          onChange={(event) =>
                            setPreviewTieba((current) =>
                              current ? { ...current, body: event.target.value } : current,
                            )
                          }
                        />
                      </label>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </section>
          ) : (
            <section className="rounded-2xl border border-line bg-white p-5" role="tabpanel">
              <h2 className="text-sm font-semibold text-ink">2. 编辑发布内容</h2>
              <p className="mt-0.5 text-xs text-ink/50">
                根据上方勾选的平台填写内容，配图（最多 9 张）会自动同步到所有已选平台。
              </p>

              <div className="mt-4 space-y-4">
                {publishWeibo ? (
                  <div>
                    <div className="flex items-center justify-between">
                      <label htmlFor="manual-weibo-text" className="text-sm font-medium text-ink">
                        微博正文
                      </label>
                      <span className="text-xs text-ink/45">
                        {manualWeiboText.trim().length} 字{manualWeiboText.trim().length > 140 ? "（较长文案）" : ""}
                      </span>
                    </div>
                    <textarea
                      id="manual-weibo-text"
                      className="mt-1.5 min-h-28 w-full rounded-xl border border-line px-3 py-2.5 text-sm outline-none focus:border-primary"
                      placeholder="输入要发布的微博内容…"
                      value={manualWeiboText}
                      onChange={(event) => setManualWeiboText(event.target.value)}
                    />
                  </div>
                ) : null}

                {publishTieba ? (
                  <div className="space-y-3 rounded-xl border border-line/80 bg-[#f8fafc] p-4">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-medium text-ink">贴吧帖子</span>
                      {publishWeibo && manualWeiboText.trim() ? (
                        <button
                          type="button"
                          onClick={() => setManualTiebaBody(manualWeiboText)}
                          className="text-xs font-medium text-primary hover:underline"
                        >
                          复用微博正文
                        </button>
                      ) : null}
                    </div>
                    <label className="block text-sm">
                      <span className="text-xs text-ink/60">标题</span>
                      <input
                        className="mt-1 h-10 w-full rounded-xl border border-line bg-white px-3 text-sm outline-none focus:border-primary"
                        placeholder="输入贴吧帖子标题"
                        value={manualTiebaTitle}
                        onChange={(event) => setManualTiebaTitle(event.target.value)}
                      />
                    </label>
                    <label className="block text-sm">
                      <span className="text-xs text-ink/60">正文</span>
                      <textarea
                        className="mt-1 min-h-24 w-full rounded-xl border border-line bg-white px-3 py-2 text-sm outline-none focus:border-primary"
                        placeholder={publishWeibo ? "留空时将自动沿用微博正文" : "输入贴吧帖子正文…"}
                        value={manualTiebaBody}
                        onChange={(event) => setManualTiebaBody(event.target.value)}
                      />
                    </label>
                  </div>
                ) : null}

                {!publishWeibo && !publishTieba ? (
                  <p className="rounded-xl border border-dashed border-line px-4 py-8 text-center text-sm text-ink/45">
                    请先在上方勾选至少一个发布平台（微博或贴吧）
                  </p>
                ) : null}

                {/* 共享配图区 */}
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-medium text-ink">
                      配图（可选，{files.length}/9）
                    </span>
                    <div className="flex items-center gap-2">
                      <label className="btn btn-secondary !h-8 cursor-pointer !rounded-lg !px-3 !text-xs !font-medium">
                        + 添加图片
                        <input
                          type="file"
                          accept="image/jpeg,image/png,image/gif"
                          multiple
                          className="hidden"
                          onChange={(event) => onPickFiles(event.target.files)}
                        />
                      </label>
                      {files.length > 0 ? (
                        <button
                          type="button"
                          className="btn btn-secondary !h-8 !rounded-lg !px-3 !text-xs !font-medium"
                          onClick={() => setFiles([])}
                        >
                          清空图片
                        </button>
                      ) : null}
                    </div>
                  </div>
                  {previews.length > 0 ? (
                    <div className="mt-3 grid grid-cols-3 gap-2.5 sm:grid-cols-5">
                      {previews.map((url, idx) => (
                        <div key={url} className="group relative aspect-square overflow-hidden rounded-xl border border-line">
                          <img src={url} alt="" className="h-full w-full object-cover" />
                          <button
                            type="button"
                            aria-label={`移除图片 ${idx + 1}`}
                            onClick={() => removeFileAt(idx)}
                            className="absolute right-1.5 top-1.5 grid h-5 w-5 place-items-center rounded-full bg-ink/75 text-xs text-white opacity-90 transition hover:bg-danger"
                          >
                            ×
                          </button>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>
              </div>

              <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-line/60 pt-4">
                <span className="text-xs text-ink/50">将发布到：{targetSummary}</span>
                <button
                  type="button"
                  className="btn btn-primary !h-10"
                  disabled={manualSending || (!publishWeibo && !publishTieba)}
                  onClick={() => void submitManual()}
                >
                  {manualSending ? "正在提交…" : "立即发布"}
                </button>
              </div>
            </section>
          )}
            </>
          )}
        </div>
      </div>

      {loginFor ? (
        <WeiboLoginDialog
          accountId={loginFor.accountId}
          onClose={() => setLoginFor(null)}
          onDone={() => {
            setLoginFor(null);
            setNotice("微博账号已绑定");
            setError("");
            void load();
          }}
        />
      ) : null}
      {tiebaBindFor ? (
        <TiebaLoginDialog
          accountId={tiebaBindFor.accountId}
          onClose={() => setTiebaBindFor(null)}
          onDone={() => {
            setTiebaBindFor(null);
            setNotice("贴吧发帖账号已绑定");
            setError("");
            void load();
          }}
        />
      ) : null}
    </div>
  );
}
