"""
冒煙測試的檢查邏輯。
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["Verdict", "check"]

# 非 ASCII 字元的比例上限。提示詞應該是英文，超過一成通常代表模型在講中文。
MAX_NON_ASCII_RATIO = 0.1


@dataclass
class Verdict:
    passed: bool
    problems: list[str] = field(default_factory=list)


def check(content: str) -> Verdict:
    """
    冒煙測試的判準：不能是空的、要有逗號、非 ASCII 字元不超過一成。

    Args:
        content: 模型的回應

    Returns:
        Verdict（是否通過、問題清單）
    """
    content = (content or "").strip()
    problems: list[str] = []

    if not content:
        problems.append("回應是空的")
        return Verdict(False, problems)

    if "," not in content:
        problems.append("沒有逗號，不像標籤格式")

    non_ascii = sum(1 for ch in content if ord(ch) > 127)
    if non_ascii / len(content) > MAX_NON_ASCII_RATIO:
        problems.append(f"有 {non_ascii} 個非 ASCII 字元，可能沒翻成英文")

    return Verdict(not problems, problems)
