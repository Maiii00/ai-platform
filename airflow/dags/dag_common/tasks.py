"""DAG 共用的 task 工廠與預設值。"""

from __future__ import annotations

from datetime import timedelta

import requests
from airflow.providers.docker.operators.docker import DockerOperator
from docker.types import Mount

from . import settings

OWNER = "jason"

# 每個工作容器都有的環境變數；PYTHONUNBUFFERED 讓 log 即時出現在 Airflow
BASE_ENV = {"MLFLOW_TRACKING_URI": settings.MLFLOW_URL, "PYTHONUNBUFFERED": "1"}


def notify_failure(context) -> None:
    """task 失敗時呼叫：寫進 log；有設定 AIP_NOTIFY_URL 時另外推播（ntfy 格式）。推播失敗不影響 task。"""
    ti = context.get("task_instance")
    message = f"{ti.dag_id}.{ti.task_id} 失敗"
    log_url = getattr(ti, "log_url", "")
    print(f"[失敗] {message} {log_url}".strip())
    if not settings.NOTIFY_URL:
        return
    try:
        requests.post(
            settings.NOTIFY_URL,
            data=f"{message}\n{log_url}".strip().encode("utf-8"),
            # HTTP 標頭只能用 ASCII，中文放在內文
            headers={"Title": "Airflow task failed", "Priority": "high", "Tags": "warning"},
            timeout=10,
        ).raise_for_status()
    except requests.RequestException as exc:
        print(f"[通知失敗] {exc}")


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


def docker_task(
    task_id: str,
    command: list[str],
    *,
    image: str,
    mounts: list[Mount],
    environment: dict | None = None,
    **kwargs,
) -> DockerOperator:
    """
    建立一個在一次性容器裡執行指令的 task。

    Args:
        task_id: Airflow 的 task 名稱
        command: 容器要執行的指令
        image: 映像檔
        mounts: 掛載清單
        environment: 環境變數
        **kwargs: 其他 DockerOperator 參數
    """
    kwargs.setdefault("network_mode", settings.NETWORK)
    kwargs.setdefault("user", settings.RUN_AS)
    return DockerOperator(
        task_id=task_id,
        image=image,
        command=command,
        mounts=mounts,
        environment=environment or {},
        auto_remove="success",  # 失敗時留著容器，方便 docker logs 看現場
        mount_tmp_dir=False,  # Airflow 跑在容器裡時，這個暫存目錄會掛載失敗
        **kwargs,
    )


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
    env = {**BASE_ENV, **(environment or {})}
    return docker_task(task_id, ["aip", *args], image=image, mounts=mounts, environment=env, **kwargs)
