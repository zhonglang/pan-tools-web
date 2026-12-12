from __future__ import annotations

import logging
import sys
from typing import Iterable

DEFAULT_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-5s [%(name)s] %(message)s"
DEFAULT_DATEFMT = "%Y-%m-%d %H:%M:%S"
_NOISY_LOGGERS: tuple[str, ...] = (
    "httpx",
    "httpcore",
    "urllib3",
    "asyncio",
)


def setup_logging(
    level: str = "INFO",
    *,
    stream=None,
    quiet: Iterable[str] = _NOISY_LOGGERS,
) -> None:
    """配置进程级日志：时间 / 等级 / logger 名 / 消息。

    重复调用会以 force 覆盖已有 handler，保证格式一致。
    """
    resolved = getattr(logging, str(level).upper(), logging.INFO)
    logging.basicConfig(
        level=resolved,
        format=DEFAULT_FORMAT,
        datefmt=DEFAULT_DATEFMT,
        stream=stream or sys.stdout,
        force=True,
    )
    for name in quiet:
        logging.getLogger(name).setLevel(logging.WARNING)
