"""
訓練管線。training/tasks/ 底下每個 <任務>.yaml 自動產生一個 DAG：train_<任務>。

    preprocess → stop_ollama → train_0..N ─┬→ start_ollama（ALL_DONE）─┐
                                            └→ gate ─────────────────────┴→ deploy

新增任務：在 training/tasks/ 加一個 yaml，dag-processor 下一輪掃描就會出現。
"""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

import pendulum
import yaml
from airflow.providers.docker.operators.docker import DockerOperator
from airflow.sdk import DAG, Param, task
from airflow.task.trigger_rule import TriggerRule
from docker.types import DeviceRequest, Mount

# compose 的 name
OLLAMA_CONTAINER = "ai-platform-ollama-1"
NETWORK = "ai-platform_default"
HF_CACHE_VOLUME = "ai-platform_hf-cache"
AIPLAT_IMAGE = "ai-platform-aiplat"
TRAINER_IMAGE = "ai-platform-trainer"

# bind mount 由主機的 docker daemon 解析，所以要給主機路徑
HOST_TRAINING_DIR = os.environ["TRAINING_DIR"]
RUN_AS = os.environ["AIRFLOW_UID"]
TASKS_DIR = Path("/opt/airflow/tasks")
GPU_POOL = "gpu"


def notify_failure(context) -> None:
    """
    task 失敗時呼叫，目前只印進 log。

    Args:
        context: Airflow 傳入的執行內容
    """
    # 之後要接 ntfy / Teams 只改這裡，DAG 不用動。
    ti = context.get("task_instance")
    print(f"[失敗] {ti.dag_id}.{ti.task_id} {getattr(ti, 'log_url', '')}".strip())


def aip(task_id: str, args: list[str], *, image: str = AIPLAT_IMAGE, **kwargs) -> DockerOperator:
    """
    建立一個在工作映像檔裡跑 aip 子指令的 task。

    Args:
        task_id: Airflow 的 task 名稱
        args: aip 後面的參數，例如 ["gate", "--task", "sdxl-prompt"]
        image: 映像檔，預設 aiplat
        **kwargs: 其他 DockerOperator 參數；extra_mounts 會加在預設掛載後面

    Returns:
        DockerOperator
    """
    mounts = [Mount(target="/training", source=HOST_TRAINING_DIR, type="bind")]
    mounts += kwargs.pop("extra_mounts", [])
    kwargs.setdefault("network_mode", NETWORK)
    return DockerOperator(
        task_id=task_id,
        image=image,
        command=["aip", *args],
        mounts=mounts,
        user=RUN_AS,
        environment={"MLFLOW_TRACKING_URI": "http://mlflow:5000"},
        auto_remove="success",  # 失敗時留著容器，方便 docker logs 看現場
        mount_tmp_dir=False,  # Airflow 跑在容器裡時，這個暫存目錄會掛載失敗
        **kwargs,
    )


def build_dag(name: str, sweep_count: int) -> DAG:
    """
    為一個任務建立完整的訓練 DAG。

    Args:
        name: 任務名
        sweep_count: sweep 有幾組，決定會有 train_0..N

    Returns:
        DAG
    """
    with DAG(
        dag_id=f"train_{name.replace('-', '_')}",
        description=f"{name}：資料集 → 訓練 → 閘門 → 上線",
        schedule=None,  # 手動觸發。要每週重訓就改成 "0 3 * * 0"
        start_date=pendulum.datetime(2026, 10, 1, tz="Asia/Taipei"),
        catchup=False,
        max_active_runs=1,
        default_args={
            "owner": "jason",
            "retries": 0,
            "execution_timeout": timedelta(hours=6),
            "on_failure_callback": notify_failure,
        },
        params={
            # current = 這次 preprocess 的結果。要完全重現舊訓練就填明確的 hash
            "dataset": "current",
            # 相對改善幅度。0 代表不變差就通過，0.02 代表要進步 2%
            "min_improvement": 0.0,
        },
        tags=["training", name],
    ) as dag:
        base = ["--task", name]

        preprocess = aip("preprocess", ["preprocess", *base], network_mode="none")

        @task(task_id="stop_ollama")
        def stop_ollama() -> None:
            """停掉 Ollama 容器，把顯存讓給訓練。"""
            import docker

            docker.from_env().containers.get(OLLAMA_CONTAINER).stop()
            print(f"{OLLAMA_CONTAINER} 已停止，顯存讓給訓練")

        @task(task_id="start_ollama", trigger_rule=TriggerRule.ALL_DONE)
        def start_ollama() -> None:
            """啟回 Ollama 容器。"""
            import docker

            docker.from_env().containers.get(OLLAMA_CONTAINER).start()
            print(f"{OLLAMA_CONTAINER} 已啟動，線上服務恢復")

        trains = [
            aip(
                f"train_{i}",
                ["train", *base, "--sweep", str(i), "--dataset", "{{ params.dataset }}"],
                image=TRAINER_IMAGE,
                extra_mounts=[Mount(target="/hf-cache", source=HF_CACHE_VOLUME, type="volume")],
                device_requests=[DeviceRequest(count=-1, capabilities=[["gpu"]])],
                pool=GPU_POOL,
            )
            for i in range(sweep_count)
        ]

        gate = aip(
            "gate",
            ["gate", *base, "--dataset", "{{ params.dataset }}", "--min-improvement", "{{ params.min_improvement }}"],
        )
        deploy = aip("deploy", ["deploy", *base])

        stopped, started = stop_ollama(), start_ollama()
        preprocess >> stopped >> trains
        trains >> started
        trains >> gate
        [started, gate] >> deploy
    return dag


def build_rollback_dag(name: str) -> DAG:
    """
    為一個任務建立回滾 DAG，在 Airflow UI 填版本號就能切換。

    Args:
        name: 任務名

    Returns:
        DAG
    """
    with DAG(
        dag_id=f"rollback_{name.replace('-', '_')}",
        description=f"{name}：把 :latest 和 champion 一起切回舊版本",
        schedule=None,
        start_date=pendulum.datetime(2026, 10, 1, tz="Asia/Taipei"),
        catchup=False,
        max_active_runs=1,
        default_args={"owner": "jasonluo", "retries": 0, "on_failure_callback": notify_failure},
        params={
            "to": Param(
                "",
                type="string",
                title="切換到哪一版",
                description="例如 v2。留空就只列出現有版本（看 rollback task 的 Logs）",
            ),
        },
        tags=["rollback", name],
    ) as dag:
        aip("rollback", ["rollback", "--task", name, "--to", "{{ params.to }}"])
    return dag


for _path in sorted(TASKS_DIR.glob("*.yaml")):
    _cfg = yaml.safe_load(_path.read_text(encoding="utf-8")) or {}
    _dag = build_dag(_path.stem, len(_cfg.get("sweep") or [{}]))
    globals()[_dag.dag_id] = _dag
    _rollback = build_rollback_dag(_path.stem)
    globals()[_rollback.dag_id] = _rollback
