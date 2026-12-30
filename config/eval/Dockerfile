# 評估用映像檔：MLflow 用戶端 + 評估腳本與題庫。
# 題庫打包進映像檔，Airflow 啟動評估容器時不需要 bind mount 主機路徑：
# Airflow 在容器裡透過 Docker Desktop 的 docker.sock 開容器，WSL 的路徑不一定對得上。
# 改了 eval/ 或評估腳本後要重新建置：docker compose build eval
FROM ghcr.io/mlflow/mlflow:v3.17.1

COPY scripts/eval_models.py scripts/check_llm.py /work/scripts/
COPY eval/ /work/eval/
WORKDIR /work
