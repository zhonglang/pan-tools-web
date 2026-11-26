import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, type User, type WeiboAccount } from "../api";
import PageHeader from "../components/PageHeader";
import UpgradeContact from "../components/UpgradeContact";

function formatTime(value: string) {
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

function statusLabel(status: string) {
  if (status === "valid") return "有效";
  if (status === "expired") return "已过期";
  return status;
}

export default function WeiboPage({ user }: { user: User }) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [accounts, setAccounts] = useState<WeiboAccount[]>([]);
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [previews, setPreviews] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [binding, setBinding] = useState(false);
  const [sending, setSending] = useState(false);

  async function load() {
    const rows = await api.weiboAccounts();
    setAccounts(rows);
    setSelected((current) => {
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
    const bound = params.get("bound");
    const err = params.get("error");
    if (bound) setNotice("微博账号已绑定");
    if (err) setError(err);
    load()
      .catch((caught: Error) => setError(caught.message))
      .finally(() => setLoading(false));
  }, [params, user.paid_features]);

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

  async function bind() {
    setBinding(true);
    setError("");
    try {
      const started = await api.weiboOAuthStart();
      window.location.href = started.authorize_url;
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "无法开始授权");
      setBinding(false);
    }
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

  function toggle(id: number) {
    setSelected((current) => {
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
        description="授权绑定多个微博账号后，可用同一文案和图片批量发博。"
        extra={
          <button type="button" className="btn btn-primary" disabled={binding} onClick={() => void bind()}>
            {binding ? "正在跳转" : "授权绑定"}
          </button>
        }
      />
      {error ? <p className="alert">{error}</p> : null}
      {notice ? <p className="rounded-xl border border-line bg-white px-4 py-3 text-sm text-ink/70">{notice}</p> : null}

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
                <p className="text-xs text-ink/50">
                  {statusLabel(account.status)} · 到期 {formatTime(account.expires_at)}
                </p>
              </div>
              <div className="flex gap-2">
                {account.status === "expired" ? (
                  <button type="button" className="btn btn-secondary" onClick={() => void bind()}>
                    重新授权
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
        <p className="mt-1 text-xs text-ink/45">{text.trim().length} 字{text.trim().length > 140 ? "（将按长文发送）" : ""}</p>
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
            {previews.map((url, index) => (
              <img key={url} src={url} alt="" className="aspect-square rounded-lg object-cover" />
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
