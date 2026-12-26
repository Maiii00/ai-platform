"""aiplat 的 log 設定。只設定 aiplat 自己的 logger，mlflow、transformers 等第三方套件維持預設。"""

from __future__ import annotations

import logging
import os
import sys


class _Formatter(logging.Formatter):
    """INFO 只印訊息；WARNING 以上加上等級，方便在 Airflow log 裡搜尋。"""

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        return message if record.levelno < logging.WARNING else f"[{record.levelname}] {message}"


def setup(level: str | None = None) -> None:
    """
    設定 aiplat logger，輸出到 stdout。重複呼叫不會重複加 handler。

    Args:
        level: log 等級；None 時讀環境變數 AIP_LOG_LEVEL，預設 INFO
    """
    logger = logging.getLogger("aiplat")
    if logger.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_Formatter())
    logger.addHandler(handler)
    logger.setLevel(level or os.environ.get("AIP_LOG_LEVEL", "INFO"))
    logger.propagate = False
