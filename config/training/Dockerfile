# 訓練映像檔：aiplat[train]（unsloth / torch cu130 / trl / mlflow）
FROM python:3.12-slim

# libgomp1 是 torch 需要的執行期，git 給 unsloth 用
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY aiplat/pyproject.toml /app/pyproject.toml
COPY aiplat/src /app/src

# torch cu130 不在 PyPI，要加 PyTorch 官方索引
RUN pip install --no-cache-dir \
      --extra-index-url https://download.pytorch.org/whl/cu130 \
      ".[train]"

# Triton 編譯 kernel 要 C 編譯器；放在 pip 之後，改這層才不會重裝 torch
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

# 容器的 UID 沒有家目錄，所有快取都指到掛載進來的 hf-cache
ENV HOME=/hf-cache
ENV HF_HOME=/hf-cache
ENV TRITON_HOME=/hf-cache
ENV TRITON_CACHE_DIR=/hf-cache/triton
ENV XDG_CACHE_HOME=/hf-cache/xdg
ENV TORCHINDUCTOR_CACHE_DIR=/hf-cache/inductor

WORKDIR /training
# 排錯：找不到 GPU 或 libcuda → 檢查 nvidia-container-toolkit；OOM → 確認 Ollama 已停止
