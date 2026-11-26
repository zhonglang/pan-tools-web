from __future__ import annotations

import json
import re
from typing import Any


class DoubaoError(Exception):
    pass


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


def chat(
    client,
    *,
    api_key: str,
    base_url: str,
    model: str,
    system: str,
    user: str,
) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    try:
        response = client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "thinking": {"type": "disabled"},
            },
            timeout=120,
        )
    except Exception as error:  # noqa: BLE001
        raise DoubaoError(f"豆包请求失败：{error}") from error
    if response.status_code >= 400:
        detail = (response.text or "")[:300]
        raise DoubaoError(f"豆包接口错误 {response.status_code}：{detail}")
    try:
        payload = response.json()
    except Exception as error:  # noqa: BLE001
        raise DoubaoError("豆包返回非 JSON") from error
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise DoubaoError("豆包返回缺少文案内容") from error
    if not isinstance(content, str) or not content.strip():
        raise DoubaoError("豆包返回文案为空")
    return content


def _strip_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, count=1, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned, count=1)
    return cleaned.strip()


def parse_manju_payload(text: str, expect_n: int) -> dict[str, Any]:
    if expect_n < 1:
        raise DoubaoError("账号数量至少为 1")
    raw = _strip_fence(text or "")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise DoubaoError("豆包返回不是合法 JSON") from error
    if not isinstance(data, dict):
        raise DoubaoError("豆包返回格式错误")
    weibo = data.get("weibo")
    tieba = data.get("tieba")
    if not isinstance(weibo, list):
        raise DoubaoError("豆包返回缺少 weibo 数组")
    texts = [str(item).strip() for item in weibo if str(item).strip()]
    if len(texts) < expect_n:
        raise DoubaoError(f"文案条数不足，需要 {expect_n} 条")
    texts = texts[:expect_n]
    if not isinstance(tieba, dict):
        raise DoubaoError("豆包返回缺少 tieba 对象")
    title = str(tieba.get("title") or "").strip()
    body = str(tieba.get("body") or "").strip()
    if not title or not body:
        raise DoubaoError("贴吧标题或正文为空")
    return {"weibo": texts, "tieba": {"title": title, "body": body}}
