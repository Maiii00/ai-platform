# 變更紀錄（RTX Spark）

格式參考 [Keep a Changelog](https://keepachangelog.com/zh-TW/1.1.0/)，版本號遵循語意化版本。這份是 RTX Spark（`spark` 分支）的紀錄，tag 為 `spark-v<版本>`。

## [未發布]

### 新增
- `windows/switch-mode.ps1`：在對話（llama-server）與圖片、影片生成（Windows 上的 ComfyUI）之間切換記憶體；install.md 新增第 13 步，含 Wan 2.2 的記憶體用量。

## [0.1.0] - 2026-12-25

首次發布。第一次部署時照 docs/install.md 的驗證清單確認，發現問題以 0.1.x 修正。

### 新增
- 架構：推論在 Windows 原生執行（llama-server，只聽本機），其他服務在 WSL2 + Docker Desktop（ADR 0009）。
- 模型服務：llama-server、LiteLLM、Open WebUI、PostgreSQL、Prometheus、Grafana（含 llama-server 推論儀表板）。
- 預設模型 Qwen3.8-Flash-Next（UD-IQ4_XS + MTP），參數逐字取自 NVIDIA 官方 RTX Spark 128GB recipe（`config/llama-cpp/`），llama.cpp b12948；`windows/start-llm.ps1` 啟動，Windows 工作排程器在登入時執行；`scripts/check_llm.py` 確認容器連得到推論服務且工具呼叫正常。
- MLflow 3.17.1（只限本機）：LiteLLM 把每次對話記成 trace；`db-init` 建立 mlflow 帳號與資料庫（可重複執行）。
- 模型評估：`docker compose run --rm eval`，10 題起始題庫，結果記到 MLflow，可設通過率門檻；評估腳本與題庫打包在評估映像檔，Airflow 啟動評估容器時不掛載主機路徑。
- Airflow 3.3.2：DAG `model_eval` 每週排程評估，低於門檻就失敗並推播通知（`NOTIFY_URL`）。
- 維運 MCP（`ops-mcp`，唯讀）：Open WebUI 的管理員可以讓模型查詢評估結果、Airflow 執行狀態、LiteLLM 用量與服務健康狀態；Airflow 新增 viewer 帳號 `ops-mcp`（ADR 0008）。
- 已查證所有容器映像檔都有 arm64 版本。主機與 GPU 指標暫不收集（容器在 WSL2 裡看不到 Windows 主機）。

### 備註
- 不做自動備份：同一顆硬碟上的備份防不了硬碟故障，等有異地儲存再加（ADR 0007）；手動匯出見 docs/install.md 第 9 步。
