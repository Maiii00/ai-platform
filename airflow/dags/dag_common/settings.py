"""部署相關的名稱與路徑。由 docker-compose.yml 的 x-airflow 以環境變數傳入，預設值供本機測試。"""

import os
from pathlib import Path

# compose 產生的名稱
NETWORK = os.environ.get("AIP_NETWORK", "ai-platform_default")
OLLAMA_CONTAINER = os.environ.get("AIP_OLLAMA_CONTAINER", "ai-platform-ollama-1")
HF_CACHE_VOLUME = os.environ.get("AIP_HF_CACHE_VOLUME", "ai-platform_hf-cache")
AIPLAT_IMAGE = os.environ.get("AIP_AIPLAT_IMAGE", "ai-platform-aiplat")
TRAINER_IMAGE = os.environ.get("AIP_TRAINER_IMAGE", "ai-platform-trainer")

# bind mount 由主機的 docker daemon 解析，要給主機路徑
HOST_TRAINING_DIR = os.environ["TRAINING_DIR"]
HOST_RAG_DIR = os.environ["RAG_DIR"]
RUN_AS = os.environ["AIRFLOW_UID"]

# Airflow 容器內，只用來讀設定檔
TASKS_DIR = Path(os.environ.get("AIP_TASKS_DIR", "/opt/airflow/tasks"))
RAG_DIR = Path(os.environ.get("AIP_RAG_DIR", "/opt/airflow/rag"))

MLFLOW_URL = os.environ.get("AIP_MLFLOW_URL", "http://mlflow:5000")
OPENWEBUI_URL = os.environ.get("AIP_OPENWEBUI_URL", "http://open-webui:8080")
GPU_POOL = "gpu"

# 失敗通知（ntfy 格式），空字串代表只寫 log
NOTIFY_URL = os.environ.get("AIP_NOTIFY_URL", "")
