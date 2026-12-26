"""
語料版本：把 build 的產出凍結成有 hash 的快照，並依 yaml 的規則檢查內容。

    rag/<知識庫>/data/sources/<來源>/<hash>/files/...       語料檔案（原樣複製）
    rag/<知識庫>/data/sources/<來源>/<hash>/manifest.json   檔案清單與各檔 sha256
    rag/<知識庫>/data/sources/<來源>/current                最近一次 build 的 hash
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import shutil
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..config import AipError
from .config import Source

log = logging.getLogger(__name__)

__all__ = ["CURRENT", "Snapshot", "resolve", "run", "snapshot", "validate"]

CURRENT = "current"


@dataclass
class Snapshot:
    hash: str
    path: Path
    created: bool  # False 代表內容和既有版本相同，沿用
    manifest: dict


def run(cmd: tuple[str, ...], cwd: Path) -> None:
    """
    在 cwd 執行外部指令，輸出直接印到 log，失敗就丟 AipError。

    Args:
        cmd: 指令與參數
        cwd: 工作目錄
    """
    log.info(f"$ {shlex.join(cmd)}")
    result = subprocess.run(cmd, cwd=cwd)
    if result.returncode != 0:
        raise AipError(f"指令失敗（exit {result.returncode}）：{shlex.join(cmd)}")


def _file_sha256(path: Path) -> str:
    """
    計算檔案的 sha256。

    Args:
        path: 檔案路徑

    Returns:
        十六進位字串
    """
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _list_files(folder: Path) -> list[Path]:
    """
    依路徑排序列出資料夾裡所有檔案（含子資料夾）。

    Args:
        folder: 資料夾

    Returns:
        檔案清單
    """
    return sorted(p for p in folder.rglob("*") if p.is_file())


def snapshot(source: Source) -> Snapshot:
    """
    把 build 產出的資料夾凍結成快照並更新 current；內容沒變就沿用既有版本。

    Args:
        source: 語料來源

    Returns:
        Snapshot
    """
    out = source.output_dir
    files = _list_files(out) if out.is_dir() else []
    if not files:
        raise AipError(f"build 沒有產出任何檔案：{out}")

    # hash 只看「相對路徑 + 內容」，和時間無關：重跑出一樣的語料就會沿用同一版
    entries = {p.relative_to(out).as_posix(): _file_sha256(p) for p in files}
    canonical = "\n".join(f"{name}\t{h}" for name, h in entries.items())
    corpus_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]

    root = source.data_dir
    target = root / corpus_hash
    created = not (target / "manifest.json").is_file()
    if created:
        # 先寫到暫存資料夾，全部完成才改名，中途失敗不會留下半套版本
        tmp = root / f".{corpus_hash}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(out, tmp / "files")
        manifest = {
            "hash": corpus_hash,
            "source": source.name,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "file_count": len(entries),
            "total_bytes": sum(p.stat().st_size for p in files),
            "files": entries,
        }
        (tmp / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.rename(target)
    else:
        manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))

    (root / CURRENT).write_text(corpus_hash + "\n", encoding="utf-8")
    return Snapshot(corpus_hash, target, created, manifest)


def resolve(source: Source, wanted: str = CURRENT) -> tuple[str, Path]:
    """
    把 "current" 或 hash 轉成快照目錄，找不到就丟 AipError。

    Args:
        source: 語料來源
        wanted: "current" 或語料 hash

    Returns:
        (hash, 快照目錄)
    """
    root = source.data_dir
    if not wanted or wanted == CURRENT:
        pointer = root / CURRENT
        if not pointer.is_file():
            raise AipError(
                f"{source.name} 還沒有任何語料版本，"
                f"先執行 aip rag build --kb {source.kb_dir.name} --source {source.name}"
            )
        wanted = pointer.read_text(encoding="utf-8").strip()
    path = root / wanted
    if not (path / "manifest.json").is_file():
        raise AipError(f"找不到語料版本 {wanted}")
    return wanted, path


def validate(source: Source, path: Path) -> tuple[int, list[str]]:
    """
    依 kb.yaml 的 validate 規則檢查快照裡的每個檔案。

    Args:
        source: 語料來源
        path: 快照目錄

    Returns:
        (檔案數, 問題清單)；問題清單是空的代表通過
    """
    files_dir = path / "files"
    files = _list_files(files_dir)
    problems = []
    if len(files) < source.min_files:
        problems.append(f"檔案只有 {len(files)} 個，少於 min_files {source.min_files}")

    # MULTILINE：^ 和 $ 對每一行生效，方便寫「某一行必須長這樣」
    require = [re.compile(p, re.MULTILINE) for p in source.require]
    forbid = [re.compile(p, re.MULTILINE) for p in source.forbid]
    missing, found, unreadable = defaultdict(list), defaultdict(list), []
    for f in files:
        rel = f.relative_to(files_dir).as_posix()
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            unreadable.append(rel)
            continue
        for rx in require:
            if not rx.search(text):
                missing[rx.pattern].append(rel)
        for rx in forbid:
            match = rx.search(text)
            if match:
                found[rx.pattern].append(f"{rel}「{match.group(0)}」")

    if unreadable:
        problems.append(f"{len(unreadable)} 個檔案不是 UTF-8，例如：{'、'.join(unreadable[:5])}")
    for pattern, names in missing.items():
        problems.append(f"{len(names)} 個檔案缺少 /{pattern}/，例如：{'、'.join(names[:5])}")
    for pattern, hits in found.items():
        problems.append(f"{len(hits)} 個檔案出現禁止的 /{pattern}/，例如：{'、'.join(hits[:5])}")
    return len(files), problems
