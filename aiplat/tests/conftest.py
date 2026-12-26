"""測試共用的 fixture。"""

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo() -> Path:
    """ai-platform 根目錄，用來讀真正的設定檔。"""
    return REPO
