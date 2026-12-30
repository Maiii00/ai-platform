# LiteLLM 加裝 mlflow-skinny，讓 callbacks: ["mlflow"] 把每次對話記成 MLflow trace。
# mlflow 是 LiteLLM 的選用依賴，官方映像檔沒有附；映像檔的 venv 由 uv 建立、沒有 pip，所以借 uv 安裝。
FROM ghcr.io/berriai/litellm:v1.103.1

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
RUN uv pip install --python /app/.venv/bin/python --no-cache "mlflow-skinny==3.17.1"
