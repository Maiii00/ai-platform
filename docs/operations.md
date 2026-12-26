# 維運：備份與常見問題

## 11. 備份

目前不做自動備份：備份檔和原始資料在同一顆硬碟，硬碟故障時會一起遺失，只能防誤刪（[ADR 0007](adr/0007-no-backup-until-offsite.md)）。有異地儲存（NAS、雲端、外接硬碟）後再加入。

需要把資料搬走時（換機器、存到外接硬碟），手動匯出到目前的資料夾：

```bash
sudo docker compose exec -T postgres pg_dumpall -U postgres | gzip > pg-$(date +%F).sql.gz
sudo docker compose stop open-webui
sudo docker run --rm -v ai-platform_open-webui-data:/data -v "$PWD":/out alpine \
  tar -czf /out/open-webui-$(date +%F).tar.gz -C /data .
sudo docker compose start open-webui
```

Open WebUI 要先停止再打包，SQLite 才不會在複製途中被寫入。匯出檔裡的帳號密碼是匯出當時的值，`.env` 要一起保存。

**還原 PostgreSQL**（到全新的 volume）：

```bash
sudo docker compose up -d postgres
gunzip -c pg-<日期>.sql.gz | sudo docker compose exec -T postgres psql -U postgres -d postgres
sudo docker compose up -d
```

先只啟動 postgres，init 腳本會建立帳號與空的資料庫；匯入時出現 `already exists` 屬正常。其他服務等匯入完成再啟動，避免它們先建立空的資料表。

**還原 Open WebUI**：

```bash
sudo docker compose stop open-webui
sudo docker run --rm -v ai-platform_open-webui-data:/data -v "$PWD":/in alpine \
  sh -c 'cd /data && rm -f webui.db-wal webui.db-shm && tar -xzf /in/open-webui-<日期>.tar.gz'
sudo docker compose start open-webui
```

## 12. 常見問題

- **服務異常**：`sudo docker compose logs --tail 50 服務名稱`。
- **MLflow 一直重啟（`No module named 'psycopg'`）**：連線字串要用 `postgresql+psycopg2://`。
- **MLflow 回 403 Invalid Host header**：compose 裡 mlflow 的 `--allowed-hosts` 要包含 `mlflow:5000`，改完 `sudo docker compose up -d mlflow`。
- **Grafana 的 LiteLLM 圖表 No data**：`config/prometheus/litellm-metrics.key` 變成資料夾時，`sudo rmdir` 刪掉，重新執行 `python3 scripts/setup_litellm.py`（[install.md](install.md) 第 5 章）產生（腳本會提示先在 LiteLLM UI 刪掉舊的 `prometheus-metrics` 金鑰），再 `sudo docker compose up -d --force-recreate prometheus`。
- **Grafana 圖表空白**：在 Explore 輸入 `nvidia_smi_` 或 `node_` 找正確的指標名稱，再改圖表的查詢。
- **DAG 沒出現**：`sudo docker compose logs --tail 50 airflow-dag-processor`。改了 `sweep` 約 30 秒後生效。
- **scheduler 出現 `permission denied ... docker.sock`**：`.env` 的 `DOCKER_GID` 改成 `getent group docker | cut -d: -f3` 的值。
- **task 出現 `no such image`**：`sudo docker compose --profile tools build aiplat trainer`。
- **task 卡在 queued**：`sudo docker compose up airflow-init` 重建 `gpu` pool。
- **訓練 OOM**：確認 Ollama 已停止，訓練期間沒有人用 ComfyUI 畫圖。
- **訓練寫入檔案失敗**：`/hf-cache` 出現 `Permission denied` 時執行 [pipelines.md](pipelines.md) 的 9.1 節的 `chown`；`/training` 的問題確認 `.env` 的 `AIRFLOW_UID` 與 `TRAINING_DIR`。
- **知識庫 index 失敗或中斷**：log 會列出失敗的檔名。直接重跑 DAG，index 會從缺的檔案接著做；之後不需要的半成品由 cleanup 刪除。
- **知識庫步驟回 401／403**：`.env` 的 `OPENWEBUI_API_KEY` 要是 `sk-` 金鑰，[install.md](install.md) 第 6 章的端點限制要包含 `/api/v1/files,/api/v1/knowledge`；改完 `.env` 後 `sudo docker compose up -d airflow-scheduler`。
- **從 Windows 貼到 Ubuntu 的中文變成 \uXXXX**：在 Ubuntu 執行的指令只用英文；中文提問與提示詞從瀏覽器貼進 Open WebUI。
