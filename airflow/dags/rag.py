"""
知識庫管線。rag/ 底下每個 <知識庫>/kb.yaml 自動產生兩個 DAG：

    rag_<知識庫>
        [來源 A: fetch → build → validate] ┐
        [來源 B: fetch → build → validate] ┴→ cleanup → index → stage → eval → gate → promote
    rag_<知識庫>_rollback   手動：列出版本，或切回舊版本

cleanup 刪掉超過 kb.yaml keep 的舊版本；index 沿用沒變的檔案，中斷後重跑會接續。
版本已經在線上時，index 以 exit code 99 結束，後面的 task 都會被略過。
新增知識庫：在 rag/ 加一個資料夾和 kb.yaml，dag-processor 下一輪掃描就會出現。
"""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

import pendulum
import yaml
from airflow.providers.docker.operators.docker import DockerOperator
from airflow.sdk import DAG, Param, TaskGroup
from docker.types import Mount

# compose 的 name
NETWORK = "ai-platform_default"
AIPLAT_IMAGE = "ai-platform-aiplat"

# bind mount 由主機的 docker daemon 解析，所以要給主機路徑
HOST_RAG_DIR = os.environ["RAG_DIR"]
RUN_AS = os.environ["AIRFLOW_UID"]
RAG_DIR = Path("/opt/airflow/rag")  # compose 以唯讀掛進 Airflow，只用來讀 kb.yaml
SKIP_EXIT = 99  # 和 aiplat/rag/commands.py 的 SKIP_EXIT 一致

ENVIRONMENT = {
    "OPENWEBUI_URL": "http://open-webui:8080",
    "MLFLOW_TRACKING_URI": "http://mlflow:5000",
    "PYTHONUNBUFFERED": "1",  # log 即時出現在 Airflow，不會等到結束才一次印出
}


def notify_failure(context) -> None:
    """
    task 失敗時呼叫，目前只印進 log。

    Args:
        context: Airflow 傳入的執行內容
    """
    ti = context.get("task_instance")
    print(f"[失敗] {ti.dag_id}.{ti.task_id} {getattr(ti, 'log_url', '')}".strip())


def aip_rag(task_id: str, args: list[str], **kwargs) -> DockerOperator:
    """
    建立一個在 aiplat 映像檔裡跑 aip rag 子指令的 task。

    和 training.py 的 aip() 做法相同，只是掛載 rag/ 而不是 training/。
    沒有共用是因為 import training.py 會把訓練 DAG 也註冊進這個檔案。

    Args:
        task_id: Airflow 的 task 名稱
        args: aip rag 後面的參數，例如 ["build", "--kb", "pokemon", "--source", "dex"]
        **kwargs: 其他 DockerOperator 參數

    Returns:
        DockerOperator
    """
    kwargs.setdefault("network_mode", NETWORK)
    return DockerOperator(
        task_id=task_id,
        image=AIPLAT_IMAGE,
        command=["aip", "rag", *args],
        mounts=[Mount(target="/rag", source=HOST_RAG_DIR, type="bind")],
        user=RUN_AS,
        environment=ENVIRONMENT,
        # 不會顯示在 Airflow UI 的環境變數
        private_environment={"OPENWEBUI_API_KEY": os.environ.get("OPENWEBUI_API_KEY", "")},
        auto_remove="success",  # 失敗時留著容器，方便 docker logs 看現場
        mount_tmp_dir=False,  # Airflow 跑在容器裡時，這個暫存目錄會掛載失敗
        **kwargs,
    )


def _default_args(hours: int) -> dict:
    """
    DAG 共用的 default_args。

    Args:
        hours: 每個 task 的執行時間上限

    Returns:
        default_args
    """
    return {
        "owner": "jason",
        "retries": 0,
        "execution_timeout": timedelta(hours=hours),
        "on_failure_callback": notify_failure,
    }


def build_dag(name: str, cfg: dict) -> DAG:
    """
    為一個知識庫建立建置到上線的 DAG。

    Args:
        name: 知識庫名
        cfg: kb.yaml 內容，用到 title、schedule、sources

    Returns:
        DAG
    """
    with DAG(
        dag_id=f"rag_{name.replace('-', '_')}",
        description=f"{cfg.get('title', name)}：語料 → 知識庫 → 評測 → 閘門 → 上線",
        schedule=cfg.get("schedule"),  # kb.yaml 沒寫就是手動觸發
        start_date=pendulum.datetime(2026, 11, 1, tz="Asia/Taipei"),
        catchup=False,
        max_active_runs=1,
        default_args=_default_args(hours=2),
        tags=["rag", name],
    ) as dag:
        kb = ["--kb", name]

        sources = cfg.get("sources") or {}
        validated, fetches = [], {}
        for source in sources:
            with TaskGroup(group_id=source):
                src = [*kb, "--source", source]
                fetch = aip_rag("fetch", ["fetch", *src])  # 要連網抓資料
                build = aip_rag("build", ["build", *src], network_mode="none")
                validate = aip_rag("validate", ["validate", *src], network_mode="none")
                fetch >> build >> validate
            fetches[source] = fetch
            validated.append(validate)

        # after：這個來源的 fetch 要等指定來源的 fetch 完成。
        # build 要讀別的來源抓的快取時用，也避免兩邊同時寫同一個快取檔
        for source, scfg in sources.items():
            for dep in (scfg or {}).get("after") or []:
                if dep not in fetches:
                    raise ValueError(f"kb.yaml 的 sources.{source}.after 寫了不存在的來源：{dep}")
                fetches[dep] >> fetches[source]

        # 第一次要上傳幾千個檔案並算 embedding，時間給長一點
        # 同時上傳幾個檔案：要和 Open WebUI「嵌入並發請求數」一致，開得比它多只會排隊
        workers = str(cfg.get("upload_workers", 2))
        index = aip_rag(
            "index",
            ["index", *kb, "--workers", workers],
            skip_on_exit_code=SKIP_EXIT,
            execution_timeout=timedelta(hours=4),
        )
        stage = aip_rag("stage", ["stage", *kb])
        evaluate = aip_rag("eval", ["eval", *kb])
        gate = aip_rag("gate", ["gate", *kb])
        promote = aip_rag("promote", ["promote", *kb])
        # cleanup 放在 index 前：清掉上次留下的舊版本與半成品（會保留 current 讓 index 接續）。
        # 不放在最後，是因為 Airflow 只看最後一層 task 決定這次執行算成功還是失敗
        cleanup = aip_rag("cleanup", ["cleanup", *kb])
        validated >> cleanup >> index >> stage >> evaluate >> gate >> promote
    return dag


def build_rollback_dag(name: str) -> DAG:
    """
    為一個知識庫建立回滾 DAG，在 Airflow UI 填版本就能切換。

    Args:
        name: 知識庫名

    Returns:
        DAG
    """
    with DAG(
        dag_id=f"rag_{name.replace('-', '_')}_rollback",
        description=f"{name}：把正式模型切回舊版本的知識庫",
        schedule=None,
        start_date=pendulum.datetime(2026, 11, 1, tz="Asia/Taipei"),
        catchup=False,
        max_active_runs=1,
        default_args=_default_args(hours=1),
        params={
            "to": Param(
                "",
                type="string",
                title="切換到哪一版",
                description="知識庫版本。留空就只列出現有版本（看 rollback task 的 Logs）",
            ),
        },
        tags=["rag", "rollback", name],
    ) as dag:
        aip_rag("rollback", ["rollback", "--kb", name, "--to", "{{ params.to }}"])
    return dag


for _path in sorted(RAG_DIR.glob("*/kb.yaml")):
    _name = _path.parent.name
    _cfg = yaml.safe_load(_path.read_text(encoding="utf-8")) or {}
    for _dag in (build_dag(_name, _cfg), build_rollback_dag(_name)):
        globals()[_dag.dag_id] = _dag
