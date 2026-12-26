# 變更紀錄

格式參考 [Keep a Changelog](https://keepachangelog.com/zh-TW/1.1.0/)，版本號遵循語意化版本。這份是主機 A（`master` 分支）的紀錄，tag 為 `host-a-v<版本>`。

## [0.1.0] - 2026-12-25

首次發布。

### 新增
- 知識庫管線（RAG）：`aip rag` 子指令與 `rag_<知識庫>`、`rag_<知識庫>_rollback` DAG，範例知識庫 pokemon。
- 任務失敗推播通知（ntfy 格式，`.env` 的 `NOTIFY_URL`）。
- `scripts/setup_litellm.py`：額度規則與金鑰改用腳本建立；Grafana 儀表板自動載入；`config/postgres/grafana-ro.sql`。
- 單元測試 38 個、GitHub Actions CI、`.env.example`、`scripts/check_dags.py`。
- 文件拆分到 `docs/`，新增架構說明與架構決策紀錄（ADR）。

### 變更
- DAG 共用程式抽成 `dag_common/`；部署相關名稱改由 compose 的 `AIP_*` 環境變數傳入。
- `TRAINING_DIR`、`RAG_DIR`、`COMFYUI_DIR` 改為必填，未設定時 compose 直接報錯。
- `rag/commands.py` 拆出 `models`、`indexing`、`evaluation`；知識庫腳本改用底線命名。
- 常駐服務加上 log 輪替、健康檢查與記憶體上限（依 32GB RAM、6GB VRAM）；訓練容器上限 16g。
- `aiplat` 的輸出改用 logging（`AIP_LOG_LEVEL` 可調整）。
- 導入 ruff、mypy，統一排版。
- 訓練資料（`training/data/`）不進版本控制，換機器時自行複製。

### 修正
- 建立 MLflow 模型時不再吞掉連線失敗等錯誤，只忽略「已存在」。

### 備註
- 不做自動備份：同一顆硬碟上的備份防不了硬碟故障，等有異地儲存再加（ADR 0007）；手動匯出見 docs/operations.md 第 11 章。

### 升級注意
- `docker compose up -d` 會因 log、健康檢查與記憶體上限設定而重建所有容器，資料在 volume 不受影響。
