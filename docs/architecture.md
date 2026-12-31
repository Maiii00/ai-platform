# 架構（RTX Spark）

```mermaid
flowchart LR
  user[使用者] --> owui[Open WebUI :8080]
  apiuser[API 使用者] --> litellm[LiteLLM :4000]
  subgraph win[Windows]
    llama[llama-server :9931（只聽本機）]
  end
  owui --> litellm -- host.docker.internal --> llama
  litellm --> pg[(PostgreSQL)]
  prom[Prometheus] --> llama
  prom --> litellm
  grafana[Grafana :3000] --> prom
  grafana --> pg
  litellm -- trace --> mlflow[MLflow :5000（本機）]
  mlflow --> pg
  airflow[Airflow :8081（本機）] -- 每週 --> evaljob[eval 容器]
  evaljob --> litellm
  evaljob --> mlflow
  airflow --> pg
  owui -- MCP --> opsmcp[ops-mcp（唯讀，不對外）]
  opsmcp --> mlflow
  opsmcp --> airflow
  opsmcp --> prom
```

- **推論在 Windows、其他在 WSL2**：RTX Spark 的官方 recipe 是 Windows 原生的 llama.cpp，所以 llama-server 跑在 Windows，其他服務在 WSL2 的 Docker Desktop（[ADR 0009](adr/0009-rtx-spark-windows-native-inference.md)）。
- **只有 LiteLLM 會呼叫 llama-server**：它只聽 `127.0.0.1`，區網連不到，所有請求都經過 LiteLLM 計費、限流，使用者 email 由 Open WebUI 以 `X-OpenWebUI-User-Email` 傳入。
- **模型用 recipe 腳本管理**：`config/llama-cpp/` 每個模型一份，參數逐字取自 NVIDIA 官方驗證的 recipe；`windows/start-llm.ps1 -Recipe <名稱>` 選用哪一份。
- **維運查詢走唯讀 MCP**：Open WebUI 的管理員可以讓模型透過 `ops-mcp` 查詢評估結果、排程狀態、用量與健康狀態；只能查、不能改（[ADR 0008](adr/0008-read-only-mcp-first.md)）。
- **和主機 A 完全獨立**：不共用檔案、不互相呼叫（[ADR 0006](adr/0006-branch-per-host.md)）。

## 資料存放位置

| 位置 | 內容 | 遺失時 |
| --- | --- | --- |
| volume `postgres-data` | LiteLLM 的金鑰、使用者、用量；MLflow 的實驗、評估與 trace；Airflow 的執行紀錄 | 無法復原 |
| volume `open-webui-data` | 使用者、對話 | 無法復原 |
| volume `mlflow-artifacts` | 評估結果檔 | 重跑評估 |
| Windows `%USERPROFILE%\.cache\huggingface` | 模型權重 | 重新下載 |
| volume `prometheus-data`、`grafana-data` | 30 天監控數據、Grafana 設定 | 不影響服務 |
| `.env` | 所有密碼 | 另外保存 |

目前沒有自動備份（[ADR 0007](adr/0007-no-backup-until-offsite.md)），需要時手動匯出（[install.md](install.md) 第 9 步）。

## 記憶體分配：分時共用

128GB 統一記憶體由 Windows、GPU 與 WSL2 共用：

| 用途 | 約略用量 |
| --- | --- |
| llama-server（Flash-Next UD-IQ4_XS，官方最低 78GB） | 80GB 以上，實機確認 |
| WSL2（所有容器，`.wslconfig` 上限） | 24GB |
| Windows 本身 | 剩下的部分 |

平常 llama-server 常駐，幾乎沒有餘裕再放其他 GPU 工作。圖片與影片在 Windows 的 ComfyUI 生成，用 `windows/switch-mode.ps1` 在對話與生成之間切換（install.md 第 13 步）；之後加入的訓練同樣要先停掉 llama-server、結束後再啟動，做法同主機 A 訓練時停掉 Ollama；訓練能不能在 WSL2 用 GPU 還要實機確認。需要同時跑其他工作時，可以改用官方的 Qwen3.8-27B recipe（約 36GB）。

## 規劃中的階段

| 階段 | 內容 |
| --- | --- |
| 1 | 模型服務（llama-server、LiteLLM、Open WebUI、監控）— 0.1.0 |
| 2 | MLflow：對話追蹤與規則評估 — 0.1.0 |
| 3 | Airflow：每週排程評估與閘門、失敗通知 — 0.1.0；訓練（基礎模型暫定 Qwen3.8-27B）與知識庫管線待確認 WSL2 能否用 GPU |
| 4 | 圖片與影片：Windows 上的 ComfyUI（Wan 2.2），以 `switch-mode.ps1` 和對話分時使用記憶體 |
| 5 | MCP 工具與 agent：唯讀維運工具 — 0.1.0；會改動系統的工具待資安階段 |
