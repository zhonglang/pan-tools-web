"""Tieba account QR login: reuse proven Baidu passport netdisk QR, then enrich for Tieba."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from app.adapters.tieba_post import fetch_profile_best_effort
from app.pans import baidu_login

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class QrLoginFailed(Exception):
    pass


@dataclass
class StartedQr:
    sign: str
    gid: str
    image: bytes
    content_type: str


@dataclass
class PolledQr:
    state: str
    cookie: str | None = None
    profile: dict[str, str] | None = None


def _cookie_map(header: str) -> dict[str, str]:
    jar: dict[str, str] = {}
    for part in (header or "").split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name and value:
            jar[name] = value
    return jar


def _cookie_header(jar: dict[str, str]) -> str:
    order = ("BDUSS", "PTOKEN", "STOKEN", "BAIDUID")
    parts = [f"{name}={jar[name]}" for name in order if name in jar]
    for name, value in jar.items():
        if name not in order:
            parts.append(f"{name}={value}")
    return "; ".join(parts)


def _absorb_response_cookies(jar: dict[str, str], response: httpx.Response) -> None:
    for name, value in response.cookies.items():
        if value:
            jar[name] = value
    for hop in response.history:
        for name, value in hop.cookies.items():
            if value:
                jar[name] = value


def _absorb_tb_stoken_from_list(jar: dict[str, str], text: str) -> None:
    if "tb#" not in text:
        return
    match = re.search(r"tb#([^\"\\,\s\]]+)", text)
    if match:
        jar["STOKEN"] = match.group(1)


def enrich_tieba_cookie(client: httpx.Client, cookie: str) -> str:
    """Visit tieba so domain STOKEN is issued; merge into cookie header."""
    jar = _cookie_map(cookie)
    if "BDUSS" not in jar:
        raise QrLoginFailed()
    try:
        response = client.get(
            "https://tieba.baidu.com/",
            headers={
                "User-Agent": USER_AGENT,
                "Cookie": _cookie_header(jar),
                "Accept": "text/html,application/xhtml+xml",
                "Referer": "https://www.baidu.com/",
            },
            timeout=20,
            follow_redirects=True,
        )
    except Exception as exc:
        raise QrLoginFailed() from exc
    _absorb_response_cookies(jar, response)
    _absorb_tb_stoken_from_list(jar, getattr(response, "text", "") or "")
    if "STOKEN" not in jar:
        try:
            second = client.get(
                "https://tieba.baidu.com/f/user/json_userinfo",
                headers={
                    "User-Agent": USER_AGENT,
                    "Cookie": _cookie_header(jar),
                    "Referer": "https://tieba.baidu.com/",
                },
                timeout=15,
                follow_redirects=True,
            )
            _absorb_response_cookies(jar, second)
            _absorb_tb_stoken_from_list(jar, getattr(second, "text", "") or "")
        except Exception:
            pass
    if "BDUSS" not in jar:
        raise QrLoginFailed()
    return _cookie_header(jar)


def start_qr(client: httpx.Client) -> StartedQr:
    try:
        started = baidu_login.start_qr(client)
    except baidu_login.QrLoginFailed as exc:
        raise QrLoginFailed() from exc
    return StartedQr(
        sign=started.sign,
        gid=started.gid,
        image=started.image,
        content_type=started.content_type,
    )


def poll_qr(client: httpx.Client, sign: str, gid: str) -> PolledQr:
    try:
        polled = baidu_login.poll_qr(client, sign, gid)
    except baidu_login.QrLoginFailed as exc:
        raise QrLoginFailed() from exc
    if polled.state in {"waiting", "scanned"}:
        return PolledQr(polled.state)
    if polled.state != "ready" or not polled.cookie:
        return PolledQr("expired")
    cookie = enrich_tieba_cookie(client, polled.cookie)
    profile = fetch_profile_best_effort(client, cookie)
    return PolledQr("ready", cookie, profile)
