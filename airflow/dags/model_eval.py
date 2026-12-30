"""
模型評估：每週用 eval/questions.jsonl 問線上的模型，通過率低於門檻就失敗並推播通知（NOTIFY_URL）。

結果記在 MLflow 的 model-eval 實驗。手動觸發時可以調整門檻，例如換模型後立刻驗證。
"""

from __future__ import annotations

import os

import pendulum
from airflow.sdk import DAG, Param
from dag_common import settings
from dag_common.tasks import default_args, docker_task

with DAG(
    dag_id="model_eval",
    description="線上模型的規則評估與閘門",
    schedule="0 3 * * 1",  # 每週一 03:00
    start_date=pendulum.datetime(2026, 12, 1, tz="Asia/Taipei"),
    catchup=False,
    max_active_runs=1,
    default_args=default_args(hours=2),
    params={
        "min_pass_rate": Param(
            0.8,
            type="number",
            minimum=0,
            maximum=1,
            title="通過率門檻",
            description="低於這個通過率就判定失敗並通知",
        ),
    },
    tags=["eval"],
) as dag:
    docker_task(
        "eval",
        ["python", "/work/scripts/eval_models.py", "--min-pass-rate", "{{ params.min_pass_rate }}"],
        image=settings.EVAL_IMAGE,
        mounts=[],
        environment={
            "MLFLOW_TRACKING_URI": settings.MLFLOW_URL,
            "LITELLM_URL": settings.LITELLM_URL,
            "EVAL_MODEL": settings.EVAL_MODEL,
            "EVAL_RECIPE": settings.EVAL_RECIPE,
            "TZ": "Asia/Taipei",
            "PYTHONUNBUFFERED": "1",
        },
        # 不會顯示在 Airflow UI
        private_environment={"LITELLM_API_KEY": os.environ.get("LITELLM_MASTER_KEY", "")},
    )
