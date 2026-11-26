"""In-memory OAuth state store (same process as API)."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass


@dataclass
class OAuthState:
    user_id: int
    expires_at: float


_STATES: dict[str, OAuthState] = {}
_TTL_SECONDS = 600


def issue_state(user_id: int) -> str:
    _purge()
    token = secrets.token_urlsafe(24)
    _STATES[token] = OAuthState(user_id=user_id, expires_at=time.time() + _TTL_SECONDS)
    return token


def take_state(state: str) -> int | None:
    _purge()
    item = _STATES.pop(state, None)
    if item is None:
        return None
    return item.user_id


def _purge() -> None:
    now = time.time()
    expired = [key for key, value in _STATES.items() if value.expires_at <= now]
    for key in expired:
        _STATES.pop(key, None)
