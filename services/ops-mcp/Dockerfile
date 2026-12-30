FROM python:3.12-slim

RUN pip install --no-cache-dir "mcp==2.3.0" "httpx==0.29.0"

COPY server.py /app/server.py
WORKDIR /app
# 以非 root 執行；只需要讀 airflow-auth volume 裡的密碼檔
USER nobody
EXPOSE 8000
CMD ["python", "-u", "server.py"]
