"""用 kb.yaml 的 eval.command 跑評測並讀回摘要。"""

from __future__ import annotations

import json
import shlex

from ..config import AipError
from . import corpus, versions
from .config import KnowledgeBase


def run_eval(kb: KnowledgeBase, record: dict, model: str) -> dict:
    """
    用指定的模型跑 kb.yaml 的評測指令，摘要存進版本紀錄。

    Args:
        kb: 知識庫設定
        record: 版本紀錄
        model: 要評測的 Open WebUI 模型 ID

    Returns:
        評測摘要（score、passed、total、errors、failed_ids、at、model）
    """
    version = record["version"]
    summary_path = kb.data_dir / "versions" / f"{version}-eval.json"
    summary_path.unlink(missing_ok=True)

    cmd = kb.eval_cmd.format(model=model, summary=summary_path, version=version)
    tags = [f"--tag={name}={h}" for name, h in record["sources"].items()]
    corpus.run(tuple(shlex.split(cmd)) + tuple(tags), kb.root)
    if not summary_path.is_file():
        raise AipError(f"評測沒有寫出摘要：{summary_path}")

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    record["eval"] = {k: summary.get(k) for k in ("score", "passed", "total", "errors", "failed_ids")}
    record["eval"]["at"] = versions.now()
    record["eval"]["model"] = model
    versions.save(kb, record)
    return record["eval"]
