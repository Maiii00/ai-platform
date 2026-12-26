"""把語料檔案同步到 Open WebUI 知識庫：列出、去重、沿用舊檔、並行上傳。"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ..config import AipError
from . import corpus, versions
from .config import KnowledgeBase
from .openwebui import OpenWebUI

log = logging.getLogger(__name__)


def corpus_files(kb: KnowledgeBase) -> list[Path]:
    """
    列出各來源 current 快照裡的所有語料檔案。

    Args:
        kb: 知識庫設定

    Returns:
        檔案清單
    """
    files = []
    for source in kb.sources.values():
        _, path = corpus.resolve(source)
        files += sorted(p for p in (path / "files").rglob("*") if p.is_file())
    return files


def corpus_entries(kb: KnowledgeBase) -> list[tuple[str, Path, str]]:
    """
    列出各來源 current 快照裡的所有語料檔案，內容 hash 直接讀 manifest，不用重算。

    Args:
        kb: 知識庫設定

    Returns:
        [(「來源/相對路徑」, 檔案路徑, sha256)]
    """
    entries = []
    for name, source in kb.sources.items():
        _, path = corpus.resolve(source)
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        for rel, digest in sorted(manifest["files"].items()):
            entries.append((f"{name}/{rel}", path / "files" / rel, digest))
    return entries


def dedupe(entries: list[tuple[str, Path, str]]) -> tuple[list[tuple[str, Path, str]], dict[str, str]]:
    """
    去掉內容完全相同的檔案，保留排在前面的那個。Open WebUI 不接受同一個知識庫有重複內容。

    Args:
        entries: corpus_entries() 的結果

    Returns:
        (要放進知識庫的檔案, {略過的檔名: 內容相同而保留的檔名})
    """
    kept, skipped = [], {}
    seen: dict[str, str] = {}
    for key, path, digest in entries:
        if digest in seen:
            skipped[path.name] = seen[digest]
            continue
        seen[digest] = path.name
        kept.append((key, path, digest))
    return kept, skipped


def remote_name(item: dict) -> str:
    """
    Open WebUI 檔案的檔名（不含資料夾）。

    Args:
        item: list_files() 的一項

    Returns:
        檔名
    """
    name = str(item.get("filename") or (item.get("meta") or {}).get("name") or "")
    return name.replace("\\", "/").rsplit("/", 1)[-1]


def reusable(kb: KnowledgeBase, version: str) -> dict[tuple[str, str], str]:
    """
    其他版本已經上傳過的檔案：內容一樣就能直接加進新知識庫，不用重新上傳。

    Args:
        kb: 知識庫設定
        version: 正在建立的版本（不算在內）

    Returns:
        {(「來源/相對路徑」, sha256): 檔案 ID}
    """
    found = {}
    for r in versions.all_records(kb):  # 由舊到新，新的蓋過舊的
        if r["version"] == version or r.get("status") == "deleted":
            continue
        for key, info in (r.get("files") or {}).items():
            found[(key, info["sha256"])] = info["file_id"]
    return found


def sync_files(kid: str, todo: list[tuple[str, Path, str]], reuse: dict, workers: int, on_done) -> list[str]:
    """
    平行把檔案放進知識庫：其他版本有同樣內容的就沿用那個檔案，沒有（或沿用失敗）才上傳。

    Args:
        kid: 知識庫 ID
        todo: 要放進去的檔案
        reuse: reusable() 的結果
        workers: 同時處理幾個（建議和 embedding 並行數一樣）
        on_done: 每完成一個就呼叫 on_done(「來源/相對路徑」, sha256, 檔案 ID)，在主執行緒執行

    Returns:
        失敗清單，每項是「檔名：原因」
    """
    local = threading.local()  # requests.Session 不保證執行緒安全，每個執行緒各用一個

    def one(key: str, path: Path, digest: str) -> tuple[str | None, str, str | None]:
        """回傳 (檔案 ID, 沿用或上傳, 失敗原因)。"""
        if not hasattr(local, "client"):
            local.client = OpenWebUI()
        old = reuse.get((key, digest))
        if old:
            try:
                local.client.add_file(kid, old)
                return old, "沿用", None
            except AipError:
                pass  # 舊檔案可能已經被清理掉，改成重新上傳
        try:
            fid = local.client.upload(path, kid)
            for _ in range(120):  # 同步模式回應時通常已處理完，保險起見再等最多 2 分鐘
                status, error = local.client.file_status(fid)
                if status not in ("pending", "processing"):
                    break
                time.sleep(1)
        except AipError as exc:
            return None, "上傳", f"{path.name}：{exc}"
        if status != "completed":
            return None, "上傳", f"{path.name}：{status} {error or ''}".strip()
        return fid, "上傳", None

    failures, done, started = [], 0, time.monotonic()
    modes: defaultdict[str, int] = defaultdict(int)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(one, *item): item for item in todo}
        for future in as_completed(futures):
            key, _, digest = futures[future]
            fid, mode, problem = future.result()
            done += 1
            if problem:
                failures.append(problem)
            else:
                modes[mode] += 1
                on_done(key, digest, fid)
            if done % 200 == 0 or done == len(todo):
                minutes = (time.monotonic() - started) / 60
                log.info(
                    f"  {done}/{len(todo)}（{minutes:.1f} 分鐘，沿用 {modes['沿用']}、"
                    f"上傳 {modes['上傳']}、失敗 {len(failures)}）",
                )
    return failures
