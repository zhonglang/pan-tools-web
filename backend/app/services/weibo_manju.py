from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters import doubao as doubao_adapter
from app.core.config import get_settings
from app.core.crypto import decrypt_cookie, encrypt_cookie
from app.crud.accounts import get_for_user
from app.models import (
    AppSetting,
    Job,
    JobItem,
    LibraryItem,
    PanAccount,
    WeiboManjuImageSource,
    WeiboManjuRun,
)
from app.pans import adapter_for
from app.pans.baidu import DirEntry
from app.pans.errors import LoginRejected, PathNotFound, TransferFailed
from app.services.tieba_accounts import (
    TiebaAccountServiceError,
    get_account as get_tieba_account,
    get_primary_valid,
    resolve_post_forum,
)
from app.services.transfers import normalize_directory
from app.services.weibo import WeiboServiceError, create_post_job, get_account

COMMENT_LABELS = (
    ("渡", "baidu_url"),
    ("跨", "quark_url"),
    ("汛", "xunlei_url"),
)

PROMPT_KEY = "weibo_manju_prompt"
DEFAULT_WEIBO_MANJU_PROMPT = """你是 AI 漫剧文案写手，严格遵守下面全部规则：

1. 用户会给出漫剧更新标题，以及需要的微博条数 N；产出：N 条独立微博文案 + 1 组贴吧（标题 + 正文）
2. 必须先联网搜索该漫剧的公开资料（剧名、人设、题材、故事主线简介），再写文案；以搜索到的整部剧设定为准
3. 内容侧重：简介「这部漫剧」是什么（人设、主线、题材氛围），可顺带提到更新进度；不要展开某一集的剧情细讲，不要编具体集数剧情
4. 微博文案要求
- 每条单独可复制，贴合真实人设与主线，不要凭空瞎编；各条风格错开，不要高度雷同
- 标签固定规范：首标签 #ai漫剧#，第二个标签直接写剧名（不加「漫剧」二字），后面按需挑选题材标签：#双男主漫剧# #漫剧更新# #漫剧安利# #古风漫剧# #豪门虐恋# #替身虐恋# #年代种田# 等，不自创冷门标签
- 若标题含集数可带上并加🔥，语言口语化、接地气，拒绝生硬 AI 模板感，突出拉扯、氛围感、人设看点
5. 贴吧文案要求
- 标题简洁：剧名 +（可选）更新信息 + 核心看点
- 正文：简介人设、故事主线、题材风格；可提更新进度；末尾放一行关键词；不要写成某一集剧情复盘
6. 搜不到可靠资料时：只写标题里已有信息，明确偏「安利/更新提醒」，禁止脑补剧情人设
7. 输出格式（必须严格遵守）
只输出一个 JSON 对象，不要 Markdown 代码围栏，结构为：
{"weibo":["文案1","文案2"],"tieba":{"title":"...","body":"..."}}
其中 weibo 数组长度必须等于用户指定的 N。
"""

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif"}


def _aware(now: datetime) -> datetime:
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def find_library_item_by_code(
    session: Session, user_id: int, code: str
) -> LibraryItem | None:
    cleaned = (code or "").strip()
    if not cleaned:
        return None
    item = session.scalars(
        select(LibraryItem).where(
            LibraryItem.user_id == user_id, LibraryItem.prefix == cleaned
        )
    ).first()
    if item is not None:
        return item
    if cleaned.isdigit():
        key = int(cleaned)
        return next(
            (
                row
                for row in session.scalars(
                    select(LibraryItem).where(LibraryItem.user_id == user_id)
                ).all()
                if row.prefix.isdigit() and int(row.prefix) == key
            ),
            None,
        )
    return None


def _comment_url(key: str, raw: str) -> str:
    url = (raw or "").strip()
    if key == "xunlei_url" and url.endswith("#"):
        url = url[:-1].rstrip()
    return url


def compose_pan_comment(
    item: LibraryItem | None, *, for_tieba: bool = False
) -> str:
    if item is None:
        return ""
    lines: list[str] = []
    for label, key in COMMENT_LABELS:
        url = _comment_url(key, str(getattr(item, key, "") or ""))
        if not url:
            continue
        if for_tieba:
            # 贴吧 post/add：裸 <a>/<br> 会乱码触发 232000；[url] 会被转成可点链接
            lines.append(f"{label}：[url]{url}[/url]")
        else:
            lines.append(f"{label}：{url}")
    if not lines:
        return ""
    if for_tieba:
        return "\n--------\n".join(lines)
    return "\n".join(lines)


def get_prompt(session: Session) -> str:
    row = session.get(AppSetting, PROMPT_KEY)
    if row is None or not (row.value or "").strip():
        return DEFAULT_WEIBO_MANJU_PROMPT
    return row.value


def set_prompt(session: Session, prompt: str) -> str:
    cleaned = (prompt or "").strip()
    if not cleaned:
        raise WeiboServiceError("提示词不能为空")
    row = session.get(AppSetting, PROMPT_KEY)
    if row is None:
        row = AppSetting(key=PROMPT_KEY, value=cleaned)
        session.add(row)
    else:
        row.value = cleaned
    session.flush()
    return cleaned


def require_doubao_config() -> tuple[str, str, str]:
    settings = get_settings()
    if not settings.doubao_api_key or not settings.doubao_model:
        raise WeiboServiceError("未配置豆包大模型（DOUBAO_API_KEY / DOUBAO_MODEL）")
    base = (settings.doubao_base_url or "").rstrip("/") or (
        "https://ark.cn-beijing.volces.com/api/v3"
    )
    return settings.doubao_api_key, base, settings.doubao_model


def generate_copy(
    session: Session, client, title: str, account_count: int
) -> dict:
    body = (title or "").strip()
    if not body:
        raise WeiboServiceError("请填写漫剧更新标题")
    count = int(account_count)
    if count < 1:
        raise WeiboServiceError("账号数量至少为 1")
    api_key, base_url, model = require_doubao_config()
    settings = get_settings()
    system = get_prompt(session)
    user = (
        f"漫剧更新标题：{body}\n"
        "请先联网搜索该漫剧的公开简介（人设、题材、故事主线），再写文案。\n"
        "重点简介「这部剧」整体内容与看点；不要介绍某一集的具体剧情。\n"
        f"请产出 {count} 条微博文案（weibo 数组长度必须为 {count}）"
        "以及 1 组贴吧标题与正文。\n"
        "只输出一个 JSON 对象，不要 Markdown、不要解释、不要代码围栏，结构必须为："
        '{"weibo":["文案1","文案2"],"tieba":{"title":"...","body":"..."}}'
    )
    try:
        raw = doubao_adapter.chat(
            client,
            api_key=api_key,
            base_url=base_url,
            model=model,
            system=system,
            user=user,
            web_search=bool(settings.doubao_web_search),
        )
        parsed = doubao_adapter.parse_manju_payload(raw, expect_n=count)
    except doubao_adapter.DoubaoError as error:
        raise WeiboServiceError(str(error)) from error
    return {
        "weibo_texts": parsed["weibo"],
        "tieba": parsed["tieba"],
    }


def get_image_source(
    session: Session, user_id: int
) -> WeiboManjuImageSource | None:
    return session.scalars(
        select(WeiboManjuImageSource).where(WeiboManjuImageSource.user_id == user_id)
    ).first()


def set_image_source(
    session: Session,
    user_id: int,
    *,
    account_id: int,
    directory: str,
    label: str,
) -> WeiboManjuImageSource:
    account = get_for_user(session, user_id, account_id)
    if account is None:
        raise WeiboServiceError("网盘账号不存在")
    if account.provider not in {"baidu", "quark", "xunlei"}:
        raise WeiboServiceError("暂不支持该网盘")
    try:
        cleaned_dir = normalize_directory(directory)
    except ValueError as error:
        raise WeiboServiceError("配图目录无效") from error
    moment = datetime.now(timezone.utc)
    row = get_image_source(session, user_id)
    if row is None:
        row = WeiboManjuImageSource(
            user_id=user_id,
            account_id=account_id,
            directory=cleaned_dir,
            label=(label or "").strip(),
            created_at=moment,
            updated_at=moment,
        )
        session.add(row)
    else:
        row.account_id = account_id
        row.directory = cleaned_dir
        row.label = (label or "").strip()
        row.updated_at = moment
    session.flush()
    return row


def _open_pan_adapter(session: Session, client, account: PanAccount):
    cookie = decrypt_cookie(
        account.cookie_ciphertext, get_settings().cookie_fernet_key
    )
    adapter = adapter_for(account.provider, client)
    if account.provider == "quark":
        return adapter, cookie
    try:
        warmed = adapter.prepare(cookie)
    except LoginRejected as error:
        account.status = "expired"
        account.updated_at = datetime.now(timezone.utc)
        raise WeiboServiceError("配图网盘登录已失效，请重新登录") from error
    if warmed != cookie:
        account.cookie_ciphertext = encrypt_cookie(
            warmed, get_settings().cookie_fernet_key
        )
        account.status = "valid"
        account.updated_at = datetime.now(timezone.utc)
    return adapter, warmed


def _is_image_name(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXTS


def list_code_image_entries(
    adapter, cookie: str, root_directory: str, code: str
) -> list[DirEntry]:
    try:
        children = adapter.list_dir(cookie, root_directory)
    except PathNotFound as error:
        raise WeiboServiceError("配图根目录不存在") from error
    except LoginRejected as error:
        raise WeiboServiceError("配图网盘登录已失效，请重新登录") from error
    cleaned = code.strip()
    folder = next(
        (
            item
            for item in children
            if item.is_dir and item.name.strip() == cleaned
        ),
        None,
    )
    if folder is None and cleaned.isdigit():
        target_num = int(cleaned)
        folder = next(
            (
                item
                for item in children
                if item.is_dir
                and item.name.strip().isdigit()
                and int(item.name.strip()) == target_num
            ),
            None,
        )
    if folder is None:
        raise WeiboServiceError("找不到编号对应的图片目录")
    try:
        files = adapter.list_dir(cookie, folder.path)
    except PathNotFound as error:
        raise WeiboServiceError("找不到编号对应的图片目录") from error
    except LoginRejected as error:
        raise WeiboServiceError("配图网盘登录已失效，请重新登录") from error
    return [
        item
        for item in files
        if (not item.is_dir) and _is_image_name(item.name)
    ]


def _code_sort_key(code: str) -> tuple[int, int, str]:
    if code.isdigit():
        return (0, int(code), code)
    return (1, 0, code)


def list_available_codes(session: Session, client, user_id: int) -> dict:
    source = get_image_source(session, user_id)
    if source is None:
        return {"configured": False, "codes": []}
    pan_account = get_for_user(session, user_id, source.account_id)
    if pan_account is None:
        raise WeiboServiceError("配图网盘账号不存在")
    if pan_account.status != "valid":
        raise WeiboServiceError("配图网盘登录已失效，请重新登录")
    pan_adapter, pan_cookie = _open_pan_adapter(session, client, pan_account)
    try:
        children = pan_adapter.list_dir(pan_cookie, source.directory)
    except PathNotFound as error:
        raise WeiboServiceError("配图根目录不存在") from error
    except LoginRejected as error:
        pan_account.status = "expired"
        pan_account.updated_at = datetime.now(timezone.utc)
        raise WeiboServiceError("配图网盘登录已失效，请重新登录") from error

    folder_codes: list[str] = []
    seen: set[str] = set()
    for entry in children:
        if not entry.is_dir:
            continue
        code = entry.name.strip()
        if not code or code in seen:
            continue
        seen.add(code)
        folder_codes.append(code)

    library_rows = list(
        session.scalars(
            select(LibraryItem).where(LibraryItem.user_id == user_id)
        ).all()
    )
    by_exact: dict[str, str] = {}
    by_num: dict[int, str] = {}
    for row in library_rows:
        prefix = (row.prefix or "").strip()
        name = (row.name or "").strip()
        if not prefix or not name:
            continue
        by_exact.setdefault(prefix, name)
        if prefix.isdigit():
            by_num.setdefault(int(prefix), name)

    codes: list[dict[str, str]] = []
    for code in sorted(folder_codes, key=_code_sort_key):
        name = by_exact.get(code, "")
        if not name and code.isdigit():
            name = by_num.get(int(code), "")
        codes.append({"code": code, "name": name})
    return {"configured": True, "codes": codes}


def download_pan_file(adapter, cookie: str, path: str) -> bytes:
    try:
        stream = adapter.open_download(cookie, path)
    except LoginRejected as error:
        raise WeiboServiceError("配图网盘登录已失效，请重新登录") from error
    except (PathNotFound, TransferFailed) as error:
        raise WeiboServiceError("下载配图失败") from error
    return b"".join(stream)


def pick_account_images_from_pool(
    pool: list[DirEntry],
    downloaded: dict[str, tuple[str, bytes]],
    adapter,
    cookie: str,
    k: int = 3,
) -> list[tuple[str, bytes]]:
    if not pool:
        return []
    chosen = random.sample(pool, k=min(k, len(pool)))
    rows: list[tuple[str, bytes]] = []
    for entry in chosen:
        cached = downloaded.get(entry.path)
        if cached is None:
            cached = (entry.name, download_pan_file(adapter, cookie, entry.path))
            downloaded[entry.path] = cached
        rows.append(cached)
    return rows


def create_manju_post_job(
    session: Session,
    client,
    user_id: int,
    *,
    title: str,
    code: str | None,
    account_ids: list[int],
    weibo_texts: list[str] | None,
    now: datetime,
    tieba: dict | None = None,
    auto_comment: bool = True,
    auto_tieba: bool = False,
    tieba_forum: str | None = None,
    tieba_account_id: int | None = None,
) -> Job:
    moment = _aware(now)
    body_title = (title or "").strip()
    if not body_title:
        raise WeiboServiceError("请填写漫剧更新标题")
    if not account_ids and not auto_tieba:
        raise WeiboServiceError("请至少选择一个发布平台（微博或贴吧）")
    cleaned_code = (code or "").strip() or None

    provided_tieba = (
        {
            "title": str(tieba.get("title") or "").strip(),
            "body": str(tieba.get("body") or "").strip(),
        }
        if isinstance(tieba, dict)
        else None
    )

    if account_ids:
        if weibo_texts is None:
            generated = generate_copy(session, client, body_title, len(account_ids))
            texts = list(generated["weibo_texts"])
            tieba_data = (
                provided_tieba
                if (provided_tieba and provided_tieba["title"] and provided_tieba["body"])
                else generated["tieba"]
            )
        else:
            texts = [str(item).strip() for item in weibo_texts]
            if len(texts) != len(account_ids):
                raise WeiboServiceError("文案条数必须与账号数一致")
            if any(not item for item in texts):
                raise WeiboServiceError("文案不能为空")
            tieba_data = provided_tieba or {"title": "", "body": ""}
    else:
        texts = []
        if provided_tieba and provided_tieba["title"] and provided_tieba["body"]:
            tieba_data = provided_tieba
        else:
            generated = generate_copy(session, client, body_title, 1)
            tieba_data = generated["tieba"]

    image_pool: list[DirEntry] = []
    pan_adapter = None
    pan_cookie = ""
    downloaded: dict[str, tuple[str, bytes]] = {}
    if cleaned_code:
        source = get_image_source(session, user_id)
        if source is None:
            raise WeiboServiceError("请先在系统配置中设置漫剧配图网盘目录")
        pan_account = get_for_user(session, user_id, source.account_id)
        if pan_account is None:
            raise WeiboServiceError("配图网盘账号不存在")
        if pan_account.status != "valid":
            raise WeiboServiceError("配图网盘登录已失效，请重新登录")
        pan_adapter, pan_cookie = _open_pan_adapter(session, client, pan_account)
        image_pool = list_code_image_entries(
            pan_adapter, pan_cookie, source.directory, cleaned_code
        )

    per_account_images: dict[int, list[tuple[str, bytes]]] | None = None
    shared_images: list[tuple[str, bytes]] = []
    if account_ids:
        per_account_images = {}
        for account_id in account_ids:
            account = get_account(session, user_id, account_id)
            if account is None:
                raise WeiboServiceError("账号不存在")
            if account.status != "valid":
                raise WeiboServiceError(f"「{account.screen_name}」已失效，请重新扫码")
            if cleaned_code:
                assert pan_adapter is not None
                per_account_images[account_id] = pick_account_images_from_pool(
                    image_pool, downloaded, pan_adapter, pan_cookie, 3
                )
            else:
                per_account_images[account_id] = []
    elif cleaned_code:
        assert pan_adapter is not None
        shared_images = pick_account_images_from_pool(
            image_pool, downloaded, pan_adapter, pan_cookie, 3
        )

    comment_text = ""
    comment_expected = False
    if auto_comment and cleaned_code:
        comment_expected = True
        library_item = find_library_item_by_code(session, user_id, cleaned_code)
        comment_text = compose_pan_comment(library_item)

    tieba_payload: dict | None = None
    if auto_tieba:
        tieba_title = str(tieba_data.get("title") or "").strip()
        tieba_body = str(tieba_data.get("body") or "").strip()
        if not tieba_title or not tieba_body:
            raise WeiboServiceError("发贴吧需要完整的标题和正文")
        if tieba_account_id is not None:
            tieba_account = get_tieba_account(session, user_id, tieba_account_id)
            if tieba_account is None:
                raise WeiboServiceError("贴吧账号不存在")
            if tieba_account.status != "valid":
                raise WeiboServiceError(
                    f"贴吧「{tieba_account.screen_name or tieba_account.tieba_uid}」已失效，请重新扫码"
                )
        else:
            tieba_account = get_primary_valid(session, user_id)
            if tieba_account is None:
                raise WeiboServiceError("请先绑定有效的贴吧发帖账号")
        try:
            forum = resolve_post_forum(
                session, client, user_id, tieba_account, tieba_forum
            )
        except TiebaAccountServiceError as error:
            raise WeiboServiceError(str(error)) from error
        tieba_comment = ""
        tieba_comment_expected = False
        if auto_comment and cleaned_code:
            tieba_comment_expected = True
            library_item = find_library_item_by_code(session, user_id, cleaned_code)
            tieba_comment = compose_pan_comment(library_item, for_tieba=True)
        tieba_payload = {
            "channel": "tieba",
            "tieba_account_id": tieba_account.id,
            "forum": forum,
            "title": tieba_title,
            "text": tieba_body,
            "image_account_id": account_ids[0] if account_ids else 0,
        }
        if tieba_comment_expected:
            tieba_payload["comment_expected"] = True
            tieba_payload["comment"] = tieba_comment

    job = create_post_job(
        session,
        user_id,
        account_ids,
        body_title,
        shared_images,
        moment,
        texts=texts if account_ids else None,
        per_account_images=per_account_images,
        directory_label=body_title[:80],
        comment=comment_text,
        comment_expected=comment_expected,
        tieba_payload=tieba_payload,
    )

    session.add(
        WeiboManjuRun(
            user_id=user_id,
            job_id=job.id,
            title=body_title,
            code=cleaned_code,
            tieba_title=str(tieba_data.get("title") or ""),
            tieba_body=str(tieba_data.get("body") or ""),
            weibo_texts_json=json.dumps(texts, ensure_ascii=False),
            created_at=moment,
        )
    )
    session.flush()
    return job
