"""部署相關的名稱與路徑。由 docker-compose.yml 的 x-airflow 以環境變數傳入，預設值供本機測試。"""

import os

# compose 產生的名稱
NETWORK = os.environ.get("AIP_NETWORK", "ai-spark_default")
# 評估腳本與題庫打包在這個映像檔裡（config/eval/Dockerfile），不掛載主機路徑
EVAL_IMAGE = os.environ.get("AIP_EVAL_IMAGE", "ai-spark-eval")

RUN_AS = os.environ["AIRFLOW_UID"]

MLFLOW_URL = os.environ.get("AIP_MLFLOW_URL", "http://mlflow:5000")
LITELLM_URL = os.environ.get("AIP_LITELLM_URL", "http://litellm:4000")

# 評估的對象：.env 的 LLM_SERVED_NAME、LLM_RECIPE
EVAL_MODEL = os.environ.get("AIP_EVAL_MODEL", "")
EVAL_RECIPE = os.environ.get("AIP_EVAL_RECIPE", "")

# 失敗通知（ntfy 格式），空字串代表只寫 log
NOTIFY_URL = os.environ.get("AIP_NOTIFY_URL", "")
