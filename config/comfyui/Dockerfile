FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      git libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*

RUN git clone --depth 1 --branch v0.38.0 \
      https://github.com/comfyanonymous/ComfyUI.git /app
WORKDIR /app

RUN pip install --no-cache-dir torch torchvision torchaudio \
      --extra-index-url https://download.pytorch.org/whl/cu130 \
 && pip install --no-cache-dir -r requirements.txt

EXPOSE 8188
