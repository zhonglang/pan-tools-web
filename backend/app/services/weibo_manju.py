from __future__ import annotations

from sqlalchemy.orm import Session

from app.adapters import doubao as doubao_adapter
from app.core.config import get_settings
from app.models import AppSetting
from app.services.weibo import WeiboServiceError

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
