"""
知識庫版本：各來源目前的語料 hash 合起來就是一個版本。

    rag/<知識庫>/data/versions/<版本>.json   來源 hash、Open WebUI 知識庫、評測與閘門結果
    rag/<知識庫>/data/current                最近一次 index 的版本
    rag/<知識庫>/data/releases.json          上線紀錄，最後一筆是現役
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from ..config import AipError
from . import corpus
from .config import KnowledgeBase

__all__ = [
    "compute",
    "load",
    "save",
    "current",
    "set_current",
    "resolve",
    "is_ready",
    "all_records",
    "releases",
    "add_release",
    "live",
    "set_live_score",
    "now",
]


def now() -> str:
    """
    現在的 UTC 時間字串。

    Returns:
        ISO 8601，到秒
    """
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, data) -> None:
    """
    先寫暫存檔再改名，寫到一半中斷也不會留下壞掉的 JSON。

    Args:
        path: 目標檔案
        data: 要寫入的資料
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def compute(kb: KnowledgeBase) -> tuple[str, dict[str, str]]:
    """
    用各來源 current 的語料 hash 算出知識庫版本。來源都沒變，版本就不變。

    Args:
        kb: 知識庫設定

    Returns:
        (版本, {來源: 語料 hash})
    """
    hashes = {name: corpus.resolve(src)[0] for name, src in sorted(kb.sources.items())}
    canonical = "\n".join(f"{name}={h}" for name, h in hashes.items())
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12], hashes


def _record_path(kb: KnowledgeBase, version: str) -> Path:
    """
    版本紀錄的路徑。

    Args:
        kb: 知識庫設定
        version: 版本

    Returns:
        rag/<知識庫>/data/versions/<版本>.json
    """
    return kb.data_dir / "versions" / f"{version}.json"


def load(kb: KnowledgeBase, version: str) -> dict | None:
    """
    讀一個版本的紀錄。

    Args:
        kb: 知識庫設定
        version: 版本

    Returns:
        紀錄；還沒建立過就是 None
    """
    path = _record_path(kb, version)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def save(kb: KnowledgeBase, record: dict) -> None:
    """
    寫入一個版本的紀錄（record["version"] 決定檔名）。

    Args:
        kb: 知識庫設定
        record: 紀錄
    """
    _write_json(_record_path(kb, record["version"]), record)


def current(kb: KnowledgeBase) -> str:
    """
    最近一次 index 的版本。

    Args:
        kb: 知識庫設定

    Returns:
        版本
    """
    pointer = kb.data_dir / corpus.CURRENT
    if not pointer.is_file():
        raise AipError(f"{kb.name} 還沒有建立過知識庫，先執行 aip rag index --kb {kb.name}")
    return pointer.read_text(encoding="utf-8").strip()


def set_current(kb: KnowledgeBase, version: str) -> None:
    """
    把 current 指向這個版本。

    Args:
        kb: 知識庫設定
        version: 版本
    """
    kb.data_dir.mkdir(parents=True, exist_ok=True)
    (kb.data_dir / corpus.CURRENT).write_text(version + "\n", encoding="utf-8")


def resolve(kb: KnowledgeBase, wanted: str = corpus.CURRENT) -> dict:
    """
    把 "current" 或版本轉成紀錄，找不到就丟 AipError。

    Args:
        kb: 知識庫設定
        wanted: "current" 或版本

    Returns:
        紀錄
    """
    version = current(kb) if not wanted or wanted == corpus.CURRENT else wanted
    record = load(kb, version)
    if record is None or not is_ready(record):
        raise AipError(f"{kb.name} 沒有建立完成的版本 {version}")
    return record


def is_ready(record: dict) -> bool:
    """
    這個版本的知識庫是不是已經建好、可以使用。

    舊紀錄沒有 status 欄位，有 file_count 就代表當時建立完成。

    Args:
        record: 版本紀錄

    Returns:
        是不是
    """
    if not record.get("knowledge_id") or record.get("status") == "deleted":
        return False
    return record.get("status", "ready" if "file_count" in record else "") == "ready"


def all_records(kb: KnowledgeBase) -> list[dict]:
    """
    所有版本紀錄，依建立時間由舊到新。

    Args:
        kb: 知識庫設定

    Returns:
        紀錄清單
    """
    records = [load(kb, p.stem) for p in (kb.data_dir / "versions").glob("*.json") if not p.stem.endswith("-eval")]
    return sorted((r for r in records if r), key=lambda r: r.get("indexed_at") or r.get("started_at") or "")


def releases(kb: KnowledgeBase) -> list[dict]:
    """
    上線紀錄，由舊到新。

    Args:
        kb: 知識庫設定

    Returns:
        紀錄清單
    """
    path = kb.data_dir / "releases.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def add_release(kb: KnowledgeBase, entry: dict) -> None:
    """
    新增一筆上線紀錄。

    Args:
        kb: 知識庫設定
        entry: 這次上線的內容
    """
    _write_json(kb.data_dir / "releases.json", releases(kb) + [entry])


def live(kb: KnowledgeBase) -> dict | None:
    """
    目前上線中的版本（最後一筆上線紀錄）。

    Args:
        kb: 知識庫設定

    Returns:
        上線紀錄；還沒上線過就是 None
    """
    history = releases(kb)
    return history[-1] if history else None


def set_live_score(kb: KnowledgeBase, score: float) -> None:
    """
    更新線上版本（最後一筆上線紀錄）的分數，gate 會拿它和新版本比較。

    Args:
        kb: 知識庫設定
        score: 評測分數
    """
    history = releases(kb)
    if not history:
        raise AipError(f"{kb.name} 還沒有上線紀錄")
    history[-1]["score"] = score
    history[-1]["scored_at"] = now()
    _write_json(kb.data_dir / "releases.json", history)
