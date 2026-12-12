from __future__ import annotations

import json
import re
from typing import Any


class DoubaoError(Exception):
    pass


def _extract_output_text(payload: dict[str, Any]) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    chunks: list[str] = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "output_text" and str(part.get("text") or "").strip():
                chunks.append(str(part["text"]).strip())
    return "\n".join(chunks).strip()


def chat(
    client,
    *,
    api_key: str,
    base_url: str,
    model: str,
    system: str,
    user: str,
    web_search: bool = False,
) -> str:
    """调用方舟 Responses API；web_search 时按方式一声明内置 tools.web_search。"""
    url = base_url.rstrip("/") + "/responses"
    body: dict[str, Any] = {
        "model": model,
        "stream": False,
        "instructions": system,
        "input": [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": user}],
            }
        ],
    }
    if web_search:
        # 方式一：Responses API 内置 web_search（勿加 sources=doubao，当前账号会 403）
        body["tools"] = [{"type": "web_search"}]
    try:
        response = client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=body,
            timeout=180,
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
    if not isinstance(payload, dict):
        raise DoubaoError("豆包返回格式错误")
    status = payload.get("status")
    if status and status not in {"completed", "incomplete"}:
        raise DoubaoError(f"豆包响应未完成：{status}")
    content = _extract_output_text(payload)
    if not content:
        raise DoubaoError("豆包返回文案为空")
    return content


def _strip_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, count=1, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned, count=1)
    return cleaned.strip()


def _loads_json_object(text: str) -> Any:
    raw = _strip_fence(text or "")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(raw[start : end + 1])
            except json.JSONDecodeError as error:
                raise DoubaoError("豆包返回不是合法 JSON") from error
        raise DoubaoError("豆包返回不是合法 JSON")


def parse_manju_payload(text: str, expect_n: int) -> dict[str, Any]:
    if expect_n < 1:
        raise DoubaoError("账号数量至少为 1")
    try:
        data = _loads_json_object(text)
    except DoubaoError:
        raise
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
