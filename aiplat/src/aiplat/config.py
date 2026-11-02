"""
任務設定：training/tasks/<任務>.yaml → Task 物件。
"""

from __future__ import annotations

import os
from dataclasses import MISSING, dataclass, fields, replace
from pathlib import Path
from typing import Any

import yaml

__all__ = ["AipError", "TrainParams", "Task", "load_task", "mlflow_uri"]


class AipError(Exception):
    """預期中的失敗。cli.main() 會印「[中止] 訊息」並以 1 結束。"""


@dataclass(frozen=True)
class TrainParams:
    epochs: float
    learning_rate: float
    batch_size: int
    grad_accum: int
    max_seq_length: int
    lora_r: int
    lora_alpha: int
    gguf_quant: str = "Q8_0"
    max_steps: int = -1
    seed: int = 3407


@dataclass(frozen=True)
class Task:
    name: str
    base_model: str
    ollama_model: str
    source: str                  # data/<任務>/ 底下的原始 CSV
    eval_size: int
    smoke_request: str
    smoke_format: str
    train: TrainParams
    sweep: tuple[dict, ...]
    root: Path                   # training/ 的絕對路徑

    @property
    def data_dir(self) -> Path:
        """
        任務的資料目錄。

        Returns:
            training/data/<任務>
        """
        return self.root / "data" / self.name

    @property
    def output_dir(self) -> Path:
        """
        任務的訓練產物目錄。

        Returns:
            training/output/<任務>
        """
        return self.root / "output" / self.name

    def train_params(self, sweep_index: int) -> TrainParams:
        """
        train 區塊套上 sweep 第 N 組覆蓋值，索引或欄位不對就丟 AipError。

        Args:
            sweep_index: yaml 裡 sweep 的第幾組，從 0 開始

        Returns:
            型別已轉好的 TrainParams
        """
        if not 0 <= sweep_index < len(self.sweep):
            raise AipError(f"sweep 只有 {len(self.sweep)} 組，沒有第 {sweep_index} 組")
        try:
            return _coerce(replace(self.train, **self.sweep[sweep_index]))
        except TypeError as exc:
            raise AipError(f"{self.name}.yaml 的 sweep[{sweep_index}] 有不認得的欄位：{exc}")


def mlflow_uri() -> str:
    """
    讀 MLflow 位址（環境變數 MLFLOW_TRACKING_URI，DAG 和 compose 都有設）。

    Returns:
        MLflow 的網址
    """
    return os.environ.get("MLFLOW_TRACKING_URI", "http://mlflow:5000")


def _get(data: dict, dotted: str, source: str) -> Any:
    """
    用點號路徑取必填值，缺少或是空值就丟 AipError。

    Args:
        data: yaml 解析後的字典
        dotted: 點號路徑，例如 "data.eval_size"
        source: 錯誤訊息裡顯示的檔名

    Returns:
        取到的值
    """
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise AipError(f"{source} 缺少設定：{dotted}")
        node = node[part]
    if node is None or node == "":
        raise AipError(f"{source} 的 {dotted} 是空的")
    return node


def _coerce(params: TrainParams) -> TrainParams:
    """
    依欄位宣告的型別轉換每個值。

    Args:
        params: 剛從 yaml 建立、型別可能不對的 TrainParams

    Returns:
        型別正確的新 TrainParams
    """
    # PyYAML 會把 2e-4 讀成字串（YAML 1.1 規定浮點數要有小數點），不能直接信任 yaml 的型別。
    # 新增 bool 欄位時要另外處理：bool("false") 的結果是 True。
    cast = {"float": float, "int": int, "str": str}
    values = {f.name: cast[f.type](getattr(params, f.name)) for f in fields(params)}
    return TrainParams(**values)


def load_task(training_dir: str | Path, name: str) -> Task:
    """
    讀 tasks/<任務>.yaml 並一次檢查完所有欄位，有問題就丟 AipError。

    Args:
        training_dir: training/ 的路徑
        name: 任務名，也就是 yaml 的檔名（不含副檔名）

    Returns:
        Task
    """
    root = Path(training_dir).resolve()
    path = root / "tasks" / f"{name}.yaml"
    if not path.is_file():
        available = sorted(p.stem for p in (root / "tasks").glob("*.yaml"))
        raise AipError(f"找不到任務 '{name}'。可用的任務：{'、'.join(available) or '（沒有）'}")

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    src = path.name

    raw_train = _get(data, "train", src)
    required = [f.name for f in fields(TrainParams) if f.default is MISSING]
    missing = [k for k in required if k not in raw_train]
    if missing:
        raise AipError(f"{src} 的 train 缺少：{'、'.join(missing)}")
    try:
        train = _coerce(TrainParams(**raw_train))
    except TypeError as exc:
        raise AipError(f"{src} 的 train 有不認得的欄位：{exc}")

    smoke = data.get("smoke_test") or {}
    return Task(
        name=name,
        base_model=_get(data, "base_model", src),
        ollama_model=_get(data, "ollama_model", src),
        source=_get(data, "data.source", src),
        eval_size=int(_get(data, "data.eval_size", src)),
        smoke_request=_get(data, "smoke_test.request", src),
        smoke_format=smoke.get("format", "tags"),
        train=train,
        sweep=tuple(data.get("sweep") or [{}]),
        root=root,
    )
