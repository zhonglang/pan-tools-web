import logging

from app.core.logging import DEFAULT_DATEFMT, DEFAULT_FORMAT, setup_logging


def test_setup_logging_uses_time_and_level(capsys):
    setup_logging("INFO")
    logger = logging.getLogger("app.worker.test")
    logger.info("job started job_id=%s type=%s", 1, "weibo_post")
    captured = capsys.readouterr().out
    assert "INFO" in captured
    assert "[app.worker.test]" in captured
    assert "job started job_id=1 type=weibo_post" in captured
    # 形如 2026-11-27 20:35:01.123
    assert captured[:4].isdigit()
    assert ":" in captured[:20]


def test_setup_logging_format_constants():
    assert "%(asctime)s" in DEFAULT_FORMAT
    assert "%(levelname)" in DEFAULT_FORMAT
    assert "%(name)s" in DEFAULT_FORMAT
    assert "%Y-%m-%d" in DEFAULT_DATEFMT
