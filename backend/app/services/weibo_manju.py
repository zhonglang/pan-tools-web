from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.adapters import doubao as doubao_adapter
from app.core.config import get_settings
from app.models import AppSetting, Job, WeiboManjuRun
from app.services.weibo import WeiboServiceError, create_post_job, get_account

PROMPT_KEY = "weibo_manju_prompt"
DEFAULT_WEIBO_MANJU_PROMPT = """你是 AI 漫剧文案写手，严格遵守下面全部规则：

1. 用户会给出漫剧更新标题，以及需要的微博条数 N；产出：N 条独立微博文案 + 1 组贴吧（标题 + 正文）
2. 微博文案要求
- 每条单独可复制，内容贴合漫剧真实人设、剧情，不要凭空瞎编设定；各条风格错开，不要高度雷同
- 标签固定规范：首标签 #ai漫剧#，第二个标签直接写剧名（不加「漫剧」二字），后面按需挑选题材标签：#双男主漫剧# #漫剧更新# #漫剧安利# #古风漫剧# #豪门虐恋# #替身虐恋# #年代种田# 等，不自创冷门标签
- 集数后面带上🔥，语言口语化、接地气，拒绝生硬 AI 模板感，突出拉扯、氛围感、人设看点
3. 贴吧文案要求
- 标题简洁抓重点，带上剧名 + 集数 + 核心看点
- 正文：开头带上更新信息，写清楚人设、故事主线、题材风格；末尾放一行关键词，方便检索
4. 额外补充规则
- 禁止编造漫剧剧情、人设，不清楚的设定不要自己脑补乱写
5. 输出格式（必须严格遵守）
只输出一个 JSON 对象，不要 Markdown 代码围栏，结构为：
{"weibo":["文案1","文案2"],"tieba":{"title":"...","body":"..."}}
其中 weibo 数组长度必须等于用户指定的 N。
"""

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif"}


def _aware(now: datetime) -> datetime:
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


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
    system = get_prompt(session)
    user = (
        f"漫剧更新标题：{body}\n"
        f"请产出 {count} 条微博文案（weibo 数组长度必须为 {count}）"
        "以及 1 组贴吧标题与正文，并严格按 system 中的 JSON 格式输出。"
    )
    try:
        raw = doubao_adapter.chat(
            client,
            api_key=api_key,
            base_url=base_url,
            model=model,
            system=system,
            user=user,
        )
        parsed = doubao_adapter.parse_manju_payload(raw, expect_n=count)
    except doubao_adapter.DoubaoError as error:
        raise WeiboServiceError(str(error)) from error
    return {
        "weibo_texts": parsed["weibo"],
        "tieba": parsed["tieba"],
    }


def pick_images(root: str, code: str, k: int = 3) -> list[Path]:
    folder = Path(root) / code
    if not folder.is_dir():
        raise WeiboServiceError("找不到编号对应的图片目录")
    files = [
        path
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS
    ]
    if not files:
        return []
    return random.sample(files, k=min(k, len(files)))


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
) -> Job:
    moment = _aware(now)
    body_title = (title or "").strip()
    if not body_title:
        raise WeiboServiceError("请填写漫剧更新标题")
    if not account_ids:
        raise WeiboServiceError("请选择微博账号")
    cleaned_code = (code or "").strip() or None

    if weibo_texts is None:
        generated = generate_copy(session, client, body_title, len(account_ids))
        texts = list(generated["weibo_texts"])
        tieba_data = generated["tieba"]
    else:
        texts = [str(item).strip() for item in weibo_texts]
        if len(texts) != len(account_ids):
            raise WeiboServiceError("文案条数必须与账号数一致")
        if any(not item for item in texts):
            raise WeiboServiceError("文案不能为空")
        if tieba and isinstance(tieba, dict):
            tieba_data = {
                "title": str(tieba.get("title") or "").strip(),
                "body": str(tieba.get("body") or "").strip(),
            }
        else:
            tieba_data = {"title": "", "body": ""}

    root = (get_settings().weibo_manju_image_root or "").strip()
    per_account_images: dict[int, list[tuple[str, bytes]]] = {}
    for account_id in account_ids:
        account = get_account(session, user_id, account_id)
        if account is None:
            raise WeiboServiceError("账号不存在")
        if account.status != "valid":
            raise WeiboServiceError(f"「{account.screen_name}」已失效，请重新扫码")
        if cleaned_code:
            if not root:
                raise WeiboServiceError(
                    "未配置漫剧图片根目录（WEIBO_MANJU_IMAGE_ROOT）"
                )
            picked = pick_images(root, cleaned_code, 3)
            per_account_images[account_id] = [
                (path.name, path.read_bytes()) for path in picked
            ]
        else:
            per_account_images[account_id] = []

    job = create_post_job(
        session,
        user_id,
        account_ids,
        body_title,
        [],
        moment,
        texts=texts,
        per_account_images=per_account_images,
        directory_label=body_title[:80],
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
