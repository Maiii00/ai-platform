# 架構

一台 GPU 主機、一份 `docker-compose.yml`。線上服務常駐，訓練與知識庫建置由 Airflow 起一次性容器執行。

## 服務關係

```mermaid
flowchart LR
  browser[使用者] --> owui[Open WebUI :8080]
  apiuser[API 使用者] --> litellm[LiteLLM :4000]
  owui --> litellm --> ollama[Ollama（GPU）]
  owui --> comfy[ComfyUI（GPU）]
  litellm --> pg[(PostgreSQL)]
  mlflow[MLflow] --> pg
  airflow[Airflow] --> pg
  airflow -- DockerOperator --> jobs[一次性容器<br/>aiplat／trainer]
  jobs --> mlflow
  jobs --> owui
  jobs --> ollama
  prom[Prometheus] --> litellm
  prom --> exporters[gpu／node exporter]
  grafana[Grafana :3000] --> prom
  grafana --> pg
```

- **對話**：Open WebUI 只連 LiteLLM，由 LiteLLM 計費、限流後轉給 Ollama。使用者 email 以 `X-OpenWebUI-User-Email` 傳給 LiteLLM，用量依人計算。
- **訓練**：`train_<任務>` 停掉 Ollama 讓出顯存 → trainer 容器訓練 → 閘門和現役比較 → 上架到 Ollama。紀錄與版本在 MLflow。
- **知識庫**：`rag_<知識庫>` 抓資料 → 產生語料並凍結成有 hash 的版本 → 上傳到 Open WebUI 知識庫 → 用 staging 模型評測 → 閘門 → 切換正式模型。
- **備份**：目前沒有自動備份（同一顆硬碟上的備份防不了硬碟故障，見 [ADR 0007](adr/0007-no-backup-until-offsite.md)），手動匯出見 [operations.md](operations.md) 第 11 章。

## 資料存放位置

| 位置 | 內容 | 遺失時 |
| --- | --- | --- |
| volume `postgres-data` | LiteLLM（金鑰、用量）、MLflow（實驗紀錄）、Airflow（執行紀錄） | 無法復原 |
| volume `open-webui-data` | 使用者、對話、知識庫檔案與向量 | 無法復原（知識庫可重跑 `rag_<知識庫>`） |
| volume `mlflow-artifacts` | 訓練產出的 LoRA 與 GGUF | 重新訓練 |
| volume `ollama-data` | 上架的模型 | 重新上架 |
| volume `prometheus-data`、`grafana-data` | 30 天監控數據、Grafana 設定 | 不影響服務 |
| volume `hf-cache` | 基礎模型權重快取 | 重新下載 |
| 主機 `training/`、`rag/` | 任務設定、原始資料；管線產物（gitignore） | 設定在 git |
| 主機 `COMFYUI_DIR` | 繪圖模型 | 重新下載 |
| `.env` | 所有密碼 | 另外保存 |

目前沒有自動備份，「無法復原」的兩個 volume 需要時手動匯出（[operations.md](operations.md) 第 11 章）。

## 記憶體上限

主機 32GB RAM、6GB VRAM。每個服務在 `docker-compose.yml` 有 `mem_limit`，是防止單一服務吃光記憶體、拖垮整台主機的保險絲，不是分配額度（加總可以超過 32GB）。超過上限的容器會被終止並自動重啟。

| 服務 | 上限 | 說明 |
| --- | --- | --- |
| ComfyUI | 12g | 6GB VRAM 放不下整個 SDXL，部分在系統記憶體 |
| Ollama | 8g | 同時載入兩個 4B 模型時，超出 VRAM 的部分用系統記憶體 |
| Open WebUI | 4g | |
| LiteLLM、PostgreSQL、Prometheus、Airflow scheduler／api-server | 2g | |
| Grafana、MLflow、Airflow dag-processor | 1g | |
| exporter | 256m | |
| 訓練容器（DAG 起的） | 16g | 訓練時 Ollama 已停止；不夠時訓練失敗並通知，不會拖垮主機 |

某個服務反覆被終止時（`docker compose ps` 看到一直重啟、`docker inspect <容器> --format '{{.State.OOMKilled}}'` 是 `true`），調高它的 `mem_limit`。

## 程式結構

```
aiplat/              aip 指令：訓練、閘門、部署、知識庫管線（工作容器內執行）
  src/aiplat/rag/    commands（命令列）、models、indexing、evaluation、corpus、versions
airflow/dags/        training.py、rag.py：只描述 DAG 結構
  dag_common/        settings（部署名稱）、tasks（task 工廠、失敗通知）
config/              各服務的設定檔與 Dockerfile
rag/<知識庫>/        kb.yaml 與該知識庫自己的腳本、評測題目
training/tasks/      每個訓練任務一個 yaml
scripts/             一次性的設定腳本
```

## 慣例

- **平台與內容分開**：`aiplat` 不認得任何特定知識庫。每個知識庫在 `kb.yaml` 宣告 `fetch`、`build`、`eval` 要執行的指令，平台只負責版本、上傳、評測、閘門與切換。新增知識庫只要新增 `rag/<名稱>/`。
- **部署名稱集中在 compose**：DAG 需要的網路、容器、映像檔名稱與服務網址，都由 `docker-compose.yml` 的 `x-airflow` 以 `AIP_*` 環境變數傳入（`dag_common/settings.py`）。
- **版本只看內容**：資料集與語料的 hash 只由內容決定，重跑出一樣的內容就沿用同一版，不會重新訓練或上傳。
- **失敗要看得到**：工作容器失敗時保留現場（`auto_remove="success"`），並推播到 `NOTIFY_URL`。
- **檢查**：`ruff check`、`ruff format --check`、`mypy`、`pytest`、`scripts/check_dags.py`，設定在根目錄 `ruff.toml` 與 `aiplat/pyproject.toml`；push 時由 GitHub Actions 執行。

設計取捨見 [adr/](adr/)。
