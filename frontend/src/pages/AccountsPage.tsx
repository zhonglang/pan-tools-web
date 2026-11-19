import { useEffect, useRef, useState } from "react";
import { api, type PanAccount } from "../api";
import PageHeader from "../components/PageHeader";

const providerName: Record<string, string> = { baidu: "百度", quark: "夸克", xunlei: "迅雷" };

function statusName(status: string) {
  if (status === "valid") return "有效";
  if (status === "expired") return "已失效";
  return status;
}

function loginHint(provider: "baidu" | "quark" | "xunlei", status: string, nickname: string | null) {
  const name = providerName[provider];
  if (status === "scanned") return "扫码成功，请在手机上点确认";
  if (status === "ready") return `已登录「${nickname ?? `${name}账号`}」`;
  if (status === "expired") return "二维码已过期，请重新发起";
  if (provider === "quark") return "打开夸克 App 扫码登录";
  if (provider === "xunlei") return "打开迅雷 App 扫码登录";
  return "打开百度网盘 App，点首页右上角「扫一扫」";
}

function PanLoginDialog({
  provider,
  accountId,
  onClose,
  onDone,
}: {
  provider: "baidu" | "quark" | "xunlei";
  accountId?: number;
  onClose: () => void;
  onDone: () => void;
}) {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [status, setStatus] = useState("waiting");
  const [nickname, setNickname] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const sessionRef = useRef<string | null>(null);

  useEffect(() => {
    let stopped = false;
    let timer = 0;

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
        if (!stopped) setError(caught instanceof Error ? caught.message : "登录失败");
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
      if (sessionRef.current) void api.cancelPanLogin(provider, sessionRef.current);
    };
  }, [accountId, provider]);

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

  return (
    <div className="fixed inset-0 z-20 grid place-items-center bg-ink/45 px-4 backdrop-blur-[2px]" role="presentation" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="pan-login-title"
        className="w-full max-w-md rounded-2xl border border-line bg-white p-6"
        onClick={(event) => event.stopPropagation()}
      >
        <h2 id="pan-login-title" className="text-xl font-semibold">
          {provider === "quark" ? "登录夸克网盘" : provider === "xunlei" ? "登录迅雷云盘" : "登录百度网盘"}
        </h2>
        <p className="mt-2 text-sm leading-6 text-ink/65">{loginHint(provider, status, nickname)}</p>
        {sessionId && status !== "ready" && status !== "expired" ? (
          <div className="mx-auto mt-6 w-fit rounded-2xl border border-line bg-white p-4">
            <img
              src={`/api/accounts/${provider}/login/${sessionId}/qrcode`}
              alt={provider === "quark" ? "夸克登录二维码" : provider === "xunlei" ? "迅雷登录二维码" : "百度登录二维码"}
              className="h-56 w-56 bg-white object-contain"
            />
          </div>
        ) : null}
        {status === "waiting" ? (
          <p className="mt-4 text-sm leading-6 text-ink/65">
            {provider === "quark"
              ? "请用夸克 App 的扫一扫。扫码后在手机上确认，再回到这里点确认绑定。"
              : provider === "xunlei"
                ? "请用迅雷 App 的扫一扫。扫码后在手机上确认，再回到这里点确认绑定。"
                : "请用百度网盘 App 首页右上角的扫一扫。如果提示「不支持在网盘内访问」，回到网盘首页，用右上角扫一扫再扫一次。"}
          </p>
        ) : null}
        {error ? <p className="alert mt-4">{error}</p> : null}
        <div className="mt-6 flex justify-end gap-3">
          <button type="button" onClick={onClose} className="btn btn-secondary">
            取消
          </button>
          <button
            type="button"
            disabled={status !== "ready" || pending}
            onClick={confirm}
            className="btn btn-primary"
          >
            {pending ? "正在绑定" : "确认绑定"}
          </button>
        </div>
      </div>
    </div>
  );
}

export default function AccountsPage() {
  const [accounts, setAccounts] = useState<PanAccount[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [loginFor, setLoginFor] = useState<{ provider: "baidu" | "quark" | "xunlei"; accountId?: number } | null>(null);

  async function load() {
    setAccounts(await api.accounts());
  }

  async function unbind(account: PanAccount) {
    const ok = window.confirm(
      `确定解绑「${account.nickname}」？相关任务与统计将一并删除，且不可恢复。`,
    );
    if (!ok) return;
    setError("");
    try {
      await api.unbindAccount(account.id);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "解绑失败");
    }
  }

  useEffect(() => {
    load()
      .catch((caught: Error) => setError(caught.message))
      .finally(() => setLoaded(true));
  }, []);

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title="网盘账号"
        description="点击绑定后扫码登录。登录成功并确认后，才会保存这个账号。"
      />

      <section className="rounded-2xl border border-line bg-white p-6">
        <h2 className="text-base font-semibold">绑定网盘</h2>
        <p className="mt-1.5 text-sm text-ink/55">不需要复制任何登录信息。</p>
        <div className="mt-5 flex flex-wrap gap-2">
          <button type="button" onClick={() => setLoginFor({ provider: "baidu" })} className="btn btn-primary">
            绑定百度
          </button>
          <button type="button" onClick={() => setLoginFor({ provider: "quark" })} className="btn btn-secondary">
            绑定夸克
          </button>
          <button type="button" onClick={() => setLoginFor({ provider: "xunlei" })} className="btn btn-secondary">
            绑定迅雷
          </button>
        </div>
      </section>

      {error ? <p className="alert mt-4">{error}</p> : null}

      <section className="mt-4 space-y-3">
        {!loaded ? <p className="rounded-2xl border border-dashed border-line bg-white px-6 py-10 text-sm text-ink/50">正在加载</p> : null}
        {loaded && accounts.length === 0 ? (
          <p className="rounded-2xl border border-dashed border-line bg-white px-6 py-10 text-sm text-ink/50">还没有绑定网盘账号。</p>
        ) : null}
        {accounts.map((account) => (
          <article key={account.id} className="rounded-2xl border border-line bg-white p-5">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-lg font-semibold">{account.nickname}</h2>
                <p className="mt-1 text-sm text-ink/55">{providerName[account.provider] ?? account.provider}</p>
              </div>
              <span className="rounded-full bg-muted px-3 py-1 text-xs font-semibold text-ink">{statusName(account.status)}</span>
            </div>
            <div className="mt-4 flex flex-wrap gap-2">
              {account.provider === "baidu" || account.provider === "quark" || account.provider === "xunlei" ? (
                <button
                  type="button"
                  onClick={() =>
                    setLoginFor({
                      provider: account.provider === "quark" ? "quark" : account.provider === "xunlei" ? "xunlei" : "baidu",
                      accountId: account.id,
                    })
                  }
                  className="btn btn-secondary"
                >
                  重新登录
                </button>
              ) : null}
              <button type="button" onClick={() => void unbind(account)} className="btn btn-secondary">
                解绑
              </button>
            </div>
          </article>
        ))}
      </section>

      {loginFor !== null ? (
        <PanLoginDialog
          provider={loginFor.provider}
          accountId={loginFor.accountId}
          onClose={() => setLoginFor(null)}
          onDone={() => {
            setLoginFor(null);
            load().catch((caught: Error) => setError(caught.message));
          }}
        />
      ) : null}
    </div>
  );
}
