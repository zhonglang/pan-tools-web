from __future__ import annotations

from sqlalchemy.orm import Session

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
