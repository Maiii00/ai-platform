#!/usr/bin/env python3
"""
用 Airflow 解析 airflow/dags，有 import 錯誤或少了預期的 DAG 就失敗。CI 與本機都能用：

    pip install "apache-airflow==3.3.2" apache-airflow-providers-docker \\
      --constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.3.2/constraints-3.12.txt
    python scripts/check_dags.py
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DAGS = ROOT / "airflow" / "dags"
EXPECTED = {
    "train_sdxl_prompt",
    "rollback_sdxl_prompt",
    "rag_pokemon",
    "rag_pokemon_rollback",
}

# compose 會傳入的環境變數；設定檔改讀 repo 裡的路徑
os.environ.setdefault("AIRFLOW_HOME", tempfile.mkdtemp(prefix="airflow-"))
os.environ.setdefault("AIRFLOW__CORE__LOAD_EXAMPLES", "False")
for key, value in {
    "TRAINING_DIR": "/host/training",
    "RAG_DIR": "/host/rag",
    "AIRFLOW_UID": "1000",
    "AIP_TASKS_DIR": str(ROOT / "training" / "tasks"),
    "AIP_RAG_DIR": str(ROOT / "rag"),
}.items():
    os.environ.setdefault(key, value)

from airflow.dag_processing.dagbag import BundleDagBag  # noqa: E402  環境變數要先設好

bag = BundleDagBag(str(DAGS), bundle_path=DAGS, bundle_name="dags-folder")
for path, error in bag.import_errors.items():
    print(f"[import 錯誤] {path}\n{error}")
missing = EXPECTED - set(bag.dags)
if missing:
    print(f"[缺少 DAG] {', '.join(sorted(missing))}")
print(f"解析出 {len(bag.dags)} 個 DAG：{', '.join(sorted(bag.dags))}")
sys.exit(1 if bag.import_errors or missing else 0)
