"""DAG 共用的 task 工廠與預設值。"""

from __future__ import annotations

from datetime import timedelta

from airflow.providers.docker.operators.docker import DockerOperator
from docker.types import Mount

from . import settings

OWNER = "jason"

# 每個工作容器都有的環境變數；PYTHONUNBUFFERED 讓 log 即時出現在 Airflow
BASE_ENV = {"MLFLOW_TRACKING_URI": settings.MLFLOW_URL, "PYTHONUNBUFFERED": "1"}


def notify_failure(context) -> None:
    """task 失敗時呼叫，目前只印進 log。之後接通知只改這裡。"""
    ti = context.get("task_instance")
    print(f"[失敗] {ti.dag_id}.{ti.task_id} {getattr(ti, 'log_url', '')}".strip())


def default_args(hours: int | None = None) -> dict:
    """
    DAG 共用的 default_args。

    Args:
        hours: 每個 task 的執行時間上限；None 代表不限制
    """
    args = {"owner": OWNER, "retries": 0, "on_failure_callback": notify_failure}
    if hours is not None:
        args["execution_timeout"] = timedelta(hours=hours)
    return args


def aip_task(
    task_id: str,
    args: list[str],
    *,
    mounts: list[Mount],
    environment: dict | None = None,
    image: str = settings.AIPLAT_IMAGE,
    **kwargs,
) -> DockerOperator:
    """
    建立一個在一次性容器裡跑 aip 子指令的 task。

    Args:
        task_id: Airflow 的 task 名稱
        args: aip 後面的參數
        mounts: 掛載清單
        environment: 額外的環境變數，加在 BASE_ENV 之上
        image: 映像檔，預設 aiplat
        **kwargs: 其他 DockerOperator 參數
    """
    kwargs.setdefault("network_mode", settings.NETWORK)
    return DockerOperator(
        task_id=task_id,
        image=image,
        command=["aip", *args],
        mounts=mounts,
        user=settings.RUN_AS,
        environment={**BASE_ENV, **(environment or {})},
        auto_remove="success",  # 失敗時留著容器，方便 docker logs 看現場
        mount_tmp_dir=False,  # Airflow 跑在容器裡時，這個暫存目錄會掛載失敗
        **kwargs,
    )
