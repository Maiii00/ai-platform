"""
品質閘門與 MLflow Model Registry。

Registry 的 version N 一律對應 Ollama 的 <模型>:vN，兩邊不各自編號。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "ModelVersion",
    "RunInfo",
    "alias_eval_loss",
    "alias_version",
    "best_run",
    "kill_stale_runs",
    "register_candidate",
    "set_alias",
]

CHAMPION = "champion"
CANDIDATE = "candidate"

# 閘門比的指標。train.py 在載入最佳 checkpoint 之後才記錄這個值。
METRIC = "best_eval_loss"


@dataclass
class RunInfo:
    run_id: str
    run_name: str
    eval_loss: float


@dataclass
class ModelVersion:
    version: str
    run_id: str
    params: dict  # 該 run 的 MLflow params，上架要從這裡拿 gguf_path
    eval_loss: float | None


def _client(tracking_uri: str):
    """
    建立 MLflow 用戶端。

    Args:
        tracking_uri: MLflow 位址

    Returns:
        MlflowClient
    """
    import mlflow
    from mlflow.tracking import MlflowClient

    mlflow.set_tracking_uri(tracking_uri)
    return MlflowClient(tracking_uri=tracking_uri)


def best_run(tracking_uri: str, experiment: str, dataset_hash: str) -> RunInfo:
    """
    找出用這份資料集訓練完成、eval_loss 最低的 run，找不到丟 LookupError。

    Args:
        tracking_uri: MLflow 位址
        experiment: experiment 名稱，等於任務名
        dataset_hash: 資料集 hash

    Returns:
        RunInfo
    """
    # 用 dataset_hash 過濾：sweep 會同時產生好幾個 run，也不該混進其他資料集的結果。
    client = _client(tracking_uri)
    exp = client.get_experiment_by_name(experiment)
    if exp is None:
        raise LookupError(f"MLflow 裡沒有 experiment '{experiment}'")

    runs = client.search_runs(
        experiment_ids=[exp.experiment_id],
        filter_string=(f"tags.dataset_hash = '{dataset_hash}' and attributes.status = 'FINISHED'"),
        order_by=[f"metrics.{METRIC} ASC"],
        max_results=50,
    )
    runs = [r for r in runs if METRIC in r.data.metrics]
    if not runs:
        raise LookupError(
            f"experiment '{experiment}' 裡找不到資料集 {dataset_hash} 的完成 run，或這些 run 都沒有 {METRIC} 指標"
        )

    best = runs[0]
    return RunInfo(
        run_id=best.info.run_id,
        run_name=best.info.run_name or best.info.run_id[:8],
        eval_loss=float(best.data.metrics[METRIC]),
    )


def alias_eval_loss(tracking_uri: str, model_name: str, alias: str) -> float | None:
    """
    取某個 alias 目前的 eval_loss。

    Args:
        tracking_uri: MLflow 位址
        model_name: Registry 的模型名稱，等於 ollama_model
        alias: 例如 "champion"

    Returns:
        eval_loss；還沒有這個 alias 時（第一次上架）回 None
    """
    found = alias_version(tracking_uri, model_name, alias)
    return found.eval_loss if found else None


def alias_version(tracking_uri: str, model_name: str, alias: str) -> ModelVersion | None:
    """
    取 alias 指向的 model version，連同那個 run 的參數。

    Args:
        tracking_uri: MLflow 位址
        model_name: Registry 的模型名稱，等於 ollama_model
        alias: "champion" 或 "candidate"

    Returns:
        ModelVersion；alias 不存在就回 None
    """
    # 上架用的 gguf_path 存在 run 的 params 裡，一併撈出來，呼叫端不必再查一次。
    from mlflow.exceptions import MlflowException

    client = _client(tracking_uri)
    try:
        version = client.get_model_version_by_alias(model_name, alias)
    except MlflowException as exc:
        # 只有「模型還沒建立」或「書籤還沒設定」才代表沒有這一版。
        # 連線失敗、403 這類錯誤要往外丟，否則閘門會誤判成第一次上架而直接放行。
        if exc.error_code in ("RESOURCE_DOES_NOT_EXIST", "INVALID_PARAMETER_VALUE") and "not found" in str(exc):
            return None
        raise
    if version is None:
        return None

    params: dict = {}
    eval_loss = None
    if version.run_id:
        run = client.get_run(version.run_id)
        params = dict(run.data.params)
        value = run.data.metrics.get(METRIC)
        eval_loss = float(value) if value is not None else None

    return ModelVersion(
        version=str(version.version),
        run_id=version.run_id or "",
        params=params,
        eval_loss=eval_loss,
    )


def set_alias(tracking_uri: str, model_name: str, alias: str, version: str) -> None:
    """
    把 alias 指到指定的版本。

    Args:
        tracking_uri: MLflow 位址
        model_name: Registry 的模型名稱，等於 ollama_model
        alias: "champion" 或 "candidate"
        version: Registry 的版本號
    """
    client = _client(tracking_uri)
    client.set_registered_model_alias(model_name, alias, version)


def register_candidate(
    tracking_uri: str,
    model_name: str,
    run: RunInfo,
    *,
    dataset_hash: str,
    artifact_path: str = "lora",
) -> str:
    """
    把 run 登錄成新的 model version，並標成 candidate。

    Args:
        tracking_uri: MLflow 位址
        model_name: Registry 的模型名稱，等於 ollama_model
        run: 通過閘門的 run
        dataset_hash: 記在 version 的 tag 上
        artifact_path: run 裡 LoRA 檔案的路徑

    Returns:
        新的版本號（字串）
    """
    # 用 create_model_version 而不是 mlflow.register_model：我們存的是 LoRA 原始檔，
    # 不是 pyfunc 模型，register_model 會去找 MLmodel 檔然後失敗。
    from mlflow.exceptions import MlflowException
    from mlflow.tracking import MlflowClient

    client: MlflowClient = _client(tracking_uri)

    try:
        client.create_registered_model(model_name)
    except MlflowException as exc:
        # 已經存在就繼續；連線失敗等其他錯誤要往外丟
        if exc.error_code != "RESOURCE_ALREADY_EXISTS":
            raise

    version = client.create_model_version(
        name=model_name,
        source=f"runs:/{run.run_id}/{artifact_path}",
        run_id=run.run_id,
        tags={"dataset_hash": dataset_hash},
    )
    client.set_registered_model_alias(model_name, CANDIDATE, version.version)
    return str(version.version)


def kill_stale_runs(tracking_uri: str, experiment: str) -> list[str]:
    """
    把還標著 RUNNING 的 run 改成 KILLED。

    Args:
        tracking_uri: MLflow 位址
        experiment: experiment 名稱，等於任務名

    Returns:
        被改掉的 run 名稱
    """
    client = _client(tracking_uri)
    exp = client.get_experiment_by_name(experiment)
    if exp is None:
        return []
    runs = client.search_runs([exp.experiment_id], filter_string="attributes.status = 'RUNNING'")
    for run in runs:
        client.set_terminated(run.info.run_id, status="KILLED")
    return [run.info.run_name for run in runs]
