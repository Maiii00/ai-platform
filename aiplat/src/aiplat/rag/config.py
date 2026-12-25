"""
知識庫設定：rag/<知識庫>/kb.yaml → KnowledgeBase 物件。

一個資料夾就是一個知識庫：設定、腳本、快取、產出、版本都在 rag/<知識庫>/ 裡面。
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..config import AipError

__all__ = ["Source", "Gate", "KnowledgeBase", "load_kb", "list_kbs"]

KB_FILE = "kb.yaml"


@dataclass(frozen=True)
class Source:
    """一個語料來源：fetch → build → validate，凍結成有 hash 的快照。"""

    name: str
    desc: str
    fetch_cmd: tuple[str, ...] | None   # None 代表資料已在本機，不用抓
    build_cmd: tuple[str, ...]
    output: str                          # build 產出的資料夾，相對知識庫資料夾
    min_files: int
    require: tuple[str, ...]             # 每個檔案都必須符合
    forbid: tuple[str, ...]              # 任何檔案都不可以出現
    kb_dir: Path                         # rag/<知識庫> 的絕對路徑

    @property
    def work_dir(self) -> Path:
        """
        fetch 與 build 指令的工作目錄。

        Returns:
            rag/<知識庫>
        """
        return self.kb_dir

    @property
    def output_dir(self) -> Path:
        """
        build 指令產出語料的資料夾。

        Returns:
            rag/<知識庫>/<output>
        """
        return self.kb_dir / self.output

    @property
    def data_dir(self) -> Path:
        """
        這個來源的快照目錄。

        Returns:
            rag/<知識庫>/data/sources/<來源>
        """
        return self.kb_dir / "data" / "sources" / self.name


@dataclass(frozen=True)
class Gate:
    min_score: float           # 最低分數
    tolerance: float           # 可以比現役低多少
    must_pass: tuple[int, ...]  # 一定要過的題號


@dataclass(frozen=True)
class KnowledgeBase:
    name: str
    title: str                  # Open WebUI 知識庫名稱的前綴
    description: str
    model: str                  # 正式模型 ID
    schedule: str | None
    sources: dict[str, Source]
    eval_cmd: str               # 含 {model}、{summary}、{version} 的指令範本
    gate: Gate
    root: Path                  # rag/<知識庫> 的絕對路徑
    keep: int = 3               # 除了線上與最新候選版，再保留幾個上線過的舊版本

    @property
    def data_dir(self) -> Path:
        """
        知識庫的版本與上線紀錄目錄。

        Returns:
            rag/<知識庫>/data
        """
        return self.root / "data"

    @property
    def staging_model(self) -> str:
        """
        評測用的 staging 模型 ID。

        Returns:
            <正式模型 ID>-staging
        """
        return f"{self.model}-staging"

    def source(self, name: str) -> Source:
        """
        取出一個語料來源，找不到就丟 AipError。

        Args:
            name: 來源名

        Returns:
            Source
        """
        if name not in self.sources:
            raise AipError(f"知識庫 {self.name} 沒有來源 '{name}'。"
                           f"可用的來源：{'、'.join(self.sources)}")
        return self.sources[name]


def list_kbs(rag_dir: str | Path) -> list[str]:
    """
    列出 rag/ 底下所有有 kb.yaml 的知識庫。

    Args:
        rag_dir: rag/ 的路徑

    Returns:
        知識庫名清單
    """
    return sorted(p.parent.name for p in Path(rag_dir).glob(f"*/{KB_FILE}"))


def _source(name: str, data: dict, kb_dir: Path, src: str) -> Source:
    """
    把 kb.yaml 的一個 sources 項目轉成 Source，順便檢查欄位。

    Args:
        name: 來源名
        data: 這個來源的設定
        kb_dir: 知識庫資料夾
        src: 錯誤訊息用的設定檔名稱

    Returns:
        Source
    """
    where = f"{src} 的 sources.{name}"
    if not data.get("build") or not data.get("output"):
        raise AipError(f"{where} 缺少 build 或 output")

    rules = data.get("validate") or {}
    require = tuple(rules.get("require") or [])
    forbid = tuple(rules.get("forbid") or [])
    # 讀設定時就編譯一次，規則寫錯會在這裡報錯，而不是跑到一半才發現
    for pattern in require + forbid:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise AipError(f"{where} 的 validate 規則寫錯：{pattern}（{exc}）")

    return Source(
        name=name,
        desc=data.get("desc", ""),
        fetch_cmd=tuple(shlex.split(data["fetch"])) if data.get("fetch") else None,
        build_cmd=tuple(shlex.split(data["build"])),
        output=data["output"],
        min_files=int(rules.get("min_files", 1)),
        require=require,
        forbid=forbid,
        kb_dir=kb_dir,
    )


def load_kb(rag_dir: str | Path, name: str) -> KnowledgeBase:
    """
    讀 rag/<知識庫>/kb.yaml 並一次檢查完所有欄位，有問題就丟 AipError。

    Args:
        rag_dir: rag/ 的路徑
        name: 知識庫名，也就是資料夾名稱

    Returns:
        KnowledgeBase
    """
    root = Path(rag_dir).resolve() / name
    path = root / KB_FILE
    if not path.is_file():
        raise AipError(f"找不到知識庫 '{name}'（{path}）。"
                       f"可用的知識庫：{'、'.join(list_kbs(rag_dir)) or '（沒有）'}")

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    src = f"{name}/{KB_FILE}"
    if data.get("name", name) != name:
        raise AipError(f"{src} 的 name 是 '{data['name']}'，和資料夾名稱不一致")

    missing = [k for k in ("title", "model", "sources") if not data.get(k)]
    if missing:
        raise AipError(f"{src} 缺少 {'、'.join(missing)}")
    sources = {n: _source(n, d or {}, root, src) for n, d in data["sources"].items()}

    eval_cmd = (data.get("eval") or {}).get("command", "")
    for key in ("{model}", "{summary}"):
        if key not in eval_cmd:
            raise AipError(f"{src} 的 eval.command 必須包含 {key}")

    gate = data.get("gate") or {}
    return KnowledgeBase(
        name=name,
        title=str(data["title"]),
        description=data.get("description", ""),
        model=str(data["model"]),
        schedule=data.get("schedule"),
        sources=sources,
        eval_cmd=eval_cmd,
        gate=Gate(
            min_score=float(gate.get("min_score", 0.0)),
            tolerance=float(gate.get("tolerance", 0.0)),
            must_pass=tuple(int(i) for i in gate.get("must_pass") or []),
        ),
        root=root,
        keep=int(data.get("keep", 3)),
    )
