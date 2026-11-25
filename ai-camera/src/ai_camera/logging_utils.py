"""日志配置。

约束：
- 设备 Token 不进入日志；
- RTSP 地址中的账号密码在打印前脱敏；
- 只记录数字、状态和错误，不记录图像内容。
"""

from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

_TOKEN_PATTERN = re.compile(r"(X-Device-Token\s*[:=]\s*)\S+", re.IGNORECASE)


class SecretRedactingFilter(logging.Filter):
    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self._secrets = [value for value in secrets if value]

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            if secret and secret in text:
                text = text.replace(secret, "***")
        return _TOKEN_PATTERN.sub(r"\1***", text)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = self._redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def configure_logging(level: str, log_dir: Path, token: str = "") -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("ai_camera")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = SecretRedactingFilter([token])

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.addFilter(redactor)
    logger.addHandler(console)

    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "camera.log",
        maxBytes=5_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)
    logger.addHandler(file_handler)

    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return logger
