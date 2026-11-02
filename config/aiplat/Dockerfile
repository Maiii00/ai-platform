# aiplat 工具映像檔（預處理、閘門、部署、回滾），不含 torch
FROM python:3.12-slim

# 不設 USER，執行時由 DockerOperator / compose 指定主機帳號的 UID
WORKDIR /app
COPY aiplat/pyproject.toml /app/pyproject.toml
COPY aiplat/src /app/src

RUN pip install --no-cache-dir .

# 主機的 training/ 掛載在這裡
WORKDIR /training
