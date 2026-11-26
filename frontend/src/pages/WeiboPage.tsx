import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, type User, type WeiboAccount } from "../api";
import PageHeader from "../components/PageHeader";
import UpgradeContact from "../components/UpgradeContact";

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
      className="fixed inset-0 z-20 grid place-items-center bg-ink/45 px-4 backdrop-blur-[2px]"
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
          <div className="mx-auto mt-6 w-fit rounded-2xl border border-line bg-white p-4">
            <img
              src={`/api/weibo/login/${sessionId}/qrcode`}
              alt="微博登录二维码"
              className="h-56 w-56 bg-white object-contain"
            />
          </div>
        ) : null}
        {status === "waiting" || status === "scanned" ? (
          <p className="mt-4 text-sm leading-6 text-ink/65">请用微博 App 的扫一扫完成登录。</p>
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
  const [accounts, setAccounts] = useState<WeiboAccount[]>([]);
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [manjuSelected, setManjuSelected] = useState<Set<number>>(() => new Set());
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [previews, setPreviews] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [checkingId, setCheckingId] = useState<number | null>(null);
  const [loginFor, setLoginFor] = useState<{ accountId?: number } | null>(null);
  const [manjuTitle, setManjuTitle] = useState("");
  const [manjuCode, setManjuCode] = useState("");
  const [manjuTexts, setManjuTexts] = useState<string[]>([]);
  const [manjuTieba, setManjuTieba] = useState<{ title: string; body: string } | null>(null);
  const [manjuBusy, setManjuBusy] = useState(false);

  async function load() {
    const rows = await api.weiboAccounts();
    setAccounts(rows);
    const prune = (current: Set<number>) => {
      const next = new Set<number>();
      for (const row of rows) {
        if (row.status === "valid" && current.has(row.id)) next.add(row.id);
      }
      return next;
    };
    setSelected(prune);
    setManjuSelected(prune);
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
    const urls = files.map((file) => URL.createObjectURL(file));
    setPreviews(urls);
    return () => {
      for (const url of urls) URL.revokeObjectURL(url);
    };
  }, [files]);

  const validAccounts = useMemo(
    () => accounts.filter((row) => row.status === "valid"),
    [accounts],
  );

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

  function toggle(id: number) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleManju(id: number) {
    setManjuSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function onPickFiles(list: FileList | null) {
    if (!list) return;
    const next = [...files, ...Array.from(list)].slice(0, 9);
    setFiles(next);
  }

  function manjuAccountIds() {
    return validAccounts.filter((row) => manjuSelected.has(row.id)).map((row) => row.id);
  }

  async function previewManju() {
    const accountIds = manjuAccountIds();
    if (!manjuTitle.trim()) {
      setError("请填写漫剧更新标题");
      return;
    }
    if (accountIds.length === 0) {
      setError("请选择至少一个微博账号");
      return;
    }
    setManjuBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api.generateWeiboManju(manjuTitle.trim(), accountIds.length);
      setManjuTexts(result.weibo_texts);
      setManjuTieba(result.tieba);
      setNotice("已生成预览，可编辑文案后发送");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "生成失败");
    } finally {
      setManjuBusy(false);
    }
  }

  async function sendManju(usePreview: boolean) {
    const accountIds = manjuAccountIds();
    if (!manjuTitle.trim()) {
      setError("请填写漫剧更新标题");
      return;
    }
    if (accountIds.length === 0) {
      setError("请选择至少一个微博账号");
      return;
    }
    if (usePreview) {
      if (manjuTexts.length !== accountIds.length) {
        setError("预览文案条数与账号数不一致，请重新生成");
        return;
      }
      if (manjuTexts.some((item) => !item.trim())) {
        setError("文案不能为空");
        return;
      }
    }
    setManjuBusy(true);
    setError("");
    try {
      const job = await api.createWeiboManjuPost({
        title: manjuTitle.trim(),
        code: manjuCode.trim() || undefined,
        account_ids: accountIds,
        weibo_texts: usePreview ? manjuTexts.map((item) => item.trim()) : undefined,
        tieba: usePreview && manjuTieba ? manjuTieba : undefined,
      });
      navigate(`/jobs/${job.id}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "发送失败");
      setManjuBusy(false);
    }
  }

  async function send() {
    if (selected.size === 0) {
      setError("请选择至少一个微博账号");
      return;
    }
    if (!text.trim() && files.length === 0) {
      setError("请填写文案或添加图片");
      return;
    }
    setSending(true);
    setError("");
    try {
      const job = await api.createWeiboPost([...selected], text, files);
      navigate(`/jobs/${job.id}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "发送失败");
      setSending(false);
    }
  }

  if (!user.paid_features) {
    return (
      <div>
        <PageHeader title="微博" description="该功能仅对付费会员开放。" />
        <UpgradeContact email={user.email} />
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <PageHeader
        title="微博"
        description="扫码绑定账号后，可手写发博或用漫剧标题生成差异化文案批量发送。"
        extra={
          <button type="button" className="btn btn-primary" onClick={() => setLoginFor({})}>
            扫码绑定
          </button>
        }
      />
      {error ? <p className="alert">{error}</p> : null}
      {notice ? <p className="rounded-xl border border-line bg-white px-4 py-3 text-sm text-ink/70">{notice}</p> : null}

      <section className="rounded-2xl border border-line bg-white p-5">
        <h2 className="text-base font-semibold">漫剧发博</h2>
        <p className="mt-1 text-sm text-ink/55">
          填写更新标题与可选编号，按勾选账号数生成文案；有编号时从本地图库为每账号随机抽图。
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          {validAccounts.map((account) => {
            const on = manjuSelected.has(account.id);
            return (
              <button
                key={`manju-${account.id}`}
                type="button"
                onClick={() => toggleManju(account.id)}
                className={`rounded-full px-3 py-1.5 text-sm font-medium ${
                  on ? "bg-primary text-white" : "bg-muted text-ink/70"
                }`}
              >
                {account.screen_name}
              </button>
            );
          })}
          {validAccounts.length === 0 ? <p className="text-sm text-ink/45">没有可用账号</p> : null}
        </div>
        <label className="mt-4 block text-sm">
          <span className="font-medium text-ink">更新标题</span>
          <input
            className="mt-2 h-10 w-full rounded-xl border border-line px-3 text-sm"
            value={manjuTitle}
            placeholder="例如：朝朝入梦更新至90集"
            onChange={(event) => setManjuTitle(event.target.value)}
          />
        </label>
        <label className="mt-4 block text-sm">
          <span className="font-medium text-ink">资源编号（可选）</span>
          <input
            className="mt-2 h-10 w-full rounded-xl border border-line px-3 text-sm"
            value={manjuCode}
            placeholder="与图片目录名完全一致，不补零"
            onChange={(event) => setManjuCode(event.target.value)}
          />
        </label>
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={manjuBusy}
            onClick={() => void previewManju()}
          >
            {manjuBusy ? "处理中" : "仅生成预览"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={manjuBusy}
            onClick={() => void sendManju(false)}
          >
            {manjuBusy ? "处理中" : "生成并发送"}
          </button>
          {manjuTexts.length > 0 ? (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={manjuBusy}
              onClick={() => void sendManju(true)}
            >
              按当前文案发送
            </button>
          ) : null}
        </div>
        {manjuTexts.length > 0 ? (
          <div className="mt-5 space-y-3">
            <p className="text-sm font-medium text-ink">微博文案预览（可编辑）</p>
            {manjuTexts.map((item, index) => (
              <label key={`manju-text-${index}`} className="block text-sm">
                <span className="text-ink/55">账号 {index + 1}</span>
                <textarea
                  className="mt-1 min-h-24 w-full rounded-xl border border-line px-3 py-2 text-sm"
                  value={item}
                  onChange={(event) => {
                    const value = event.target.value;
                    setManjuTexts((rows) => rows.map((row, i) => (i === index ? value : row)));
                  }}
                />
              </label>
            ))}
          </div>
        ) : null}
        {manjuTieba ? (
          <div className="mt-5 rounded-xl border border-dashed border-line bg-[#f8fafc] p-4">
            <p className="text-sm font-medium text-ink">贴吧文案（本期仅保存，不发送）</p>
            <p className="mt-2 text-sm font-medium text-ink/80">{manjuTieba.title}</p>
            <p className="mt-2 whitespace-pre-wrap text-sm leading-6 text-ink/65">{manjuTieba.body}</p>
          </div>
        ) : null}
      </section>

      <section className="rounded-2xl border border-line bg-white p-5">
        <h2 className="text-base font-semibold">已绑定账号</h2>
        {loading ? <p className="mt-4 text-sm text-ink/50">正在加载</p> : null}
        {!loading && accounts.length === 0 ? (
          <p className="mt-4 text-sm text-ink/50">还没有绑定微博账号。</p>
        ) : null}
        <div className="mt-4 space-y-3">
          {accounts.map((account) => (
            <article key={account.id} className="flex items-center gap-3 rounded-xl border border-line px-4 py-3">
              {account.avatar_url ? (
                <img src={account.avatar_url} alt="" className="h-10 w-10 rounded-full object-cover" />
              ) : (
                <div className="grid h-10 w-10 place-items-center rounded-full bg-muted text-xs text-ink/45">微</div>
              )}
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{account.screen_name}</p>
                <p className="text-xs text-ink/50">{statusLabel(account.status)}</p>
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={checkingId === account.id}
                  onClick={() => void check(account)}
                >
                  {checkingId === account.id ? "检测中" : "检测状态"}
                </button>
                {account.status === "expired" ? (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setLoginFor({ accountId: account.id })}
                  >
                    重新扫码
                  </button>
                ) : null}
                <button type="button" className="btn btn-secondary" onClick={() => void unbind(account)}>
                  解绑
                </button>
              </div>
            </article>
          ))}
        </div>
      </section>

      <section className="rounded-2xl border border-line bg-white p-5">
        <h2 className="text-base font-semibold">发博</h2>
        <p className="mt-1 text-sm text-ink/55">勾选账号后填写文案，可选最多 9 张图片。</p>
        <div className="mt-4 flex flex-wrap gap-2">
          {validAccounts.map((account) => {
            const on = selected.has(account.id);
            return (
              <button
                key={account.id}
                type="button"
                onClick={() => toggle(account.id)}
                className={`rounded-full px-3 py-1.5 text-sm font-medium ${
                  on ? "bg-primary text-white" : "bg-muted text-ink/70"
                }`}
              >
                {account.screen_name}
              </button>
            );
          })}
          {validAccounts.length === 0 ? <p className="text-sm text-ink/45">没有可用账号</p> : null}
        </div>
        <textarea
          className="mt-4 min-h-32 w-full rounded-xl border border-line px-3 py-2 text-sm"
          placeholder="写点什么…"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <p className="mt-1 text-xs text-ink/45">
          {text.trim().length} 字{text.trim().length > 140 ? "（较长文案）" : ""}
        </p>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <label className="btn btn-secondary cursor-pointer">
            添加图片
            <input
              type="file"
              accept="image/jpeg,image/png,image/gif"
              multiple
              className="hidden"
              onChange={(event) => onPickFiles(event.target.files)}
            />
          </label>
          {files.length > 0 ? (
            <button type="button" className="btn btn-secondary" onClick={() => setFiles([])}>
              清空图片
            </button>
          ) : null}
          <button type="button" className="btn btn-primary ml-auto" disabled={sending} onClick={() => void send()}>
            {sending ? "正在提交" : "发送"}
          </button>
        </div>
        {previews.length > 0 ? (
          <div className="mt-4 grid grid-cols-3 gap-2 sm:grid-cols-4">
            {previews.map((url) => (
              <img key={url} src={url} alt="" className="aspect-square rounded-lg object-cover" />
            ))}
          </div>
        ) : null}
      </section>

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
    </div>
  );
}
