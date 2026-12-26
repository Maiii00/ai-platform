# AI 平台（主機 A）

> 這個分支是主機 A 的安裝。每台機器一個分支：RTX Spark 見 `spark` 分支（[ADR 0006](docs/adr/0006-branch-per-host.md)）。

在一台 Ubuntu + NVIDIA GPU（6GB 以上）的機器上，用 Docker 架好以下服務：Ollama 跑聊天模型，LiteLLM 負責計費與限流，Open WebUI 是使用者介面，ComfyUI 負責繪圖與修圖，Prometheus 與 Grafana 負責監控，MLflow 與 Airflow 負責訓練、知識庫更新與上線。

已驗證的版本：

| 元件 | 版本 | 元件 | 版本 |
| --- | --- | --- | --- |
| Ubuntu | 26.04 | NVIDIA 驅動 | 595（CUDA 13.2） |
| Docker | apt 的 `docker.io` | NVIDIA Container Toolkit | 1.20.1 |
| Ollama | 0.40.0 | Open WebUI | 0.11.4 |
| LiteLLM | v1.103.1 | PostgreSQL | 16（pgvector 0.8.7） |
| ComfyUI | v0.38.0（PyTorch cu130） | MLflow | v3.17.1 |
| Airflow | 3.3.2 | Grafana | 13.2.4 |
| Prometheus | v3.15.0 | node_exporter / nvidia_gpu_exporter | v1.12.1 / 1.15.1 |

| 入口 | 網址 | 登入 |
| --- | --- | --- |
| Open WebUI | `http://機器IP:8080` | [安裝手冊](docs/install.md)第 3 章建立的管理員 |
| LiteLLM | `http://機器IP:4000/ui` | `admin`／`.env` 的 `LITELLM_MASTER_KEY` |
| Grafana | `http://機器IP:3000` | `admin`／`.env` 的 `GRAFANA_ADMIN_PASSWORD` |
| MLflow | `http://127.0.0.1:5000` | 無 |
| Airflow | `http://127.0.0.1:8081` | `admin`／[管線](docs/pipelines.md) 9.1 節的密碼 |

MLflow 與 Airflow 只限本機，從別台電腦用 `ssh -L 8081:127.0.0.1:8081 帳號@機器IP` 轉送後開啟。查 `.env` 裡的值：`grep '^名稱=' ~/ai-platform/.env | cut -d= -f2`。

## 文件

| 文件 | 內容 |
| --- | --- |
| [docs/install.md](docs/install.md) | 安裝與初始設定（第 1～8 章）：系統、密碼、各服務設定、監控 |
| [docs/pipelines.md](docs/pipelines.md) | 訓練管線與知識庫管線（第 9～10 章） |
| [docs/operations.md](docs/operations.md) | 備份與還原、常見問題（第 11～12 章） |
| [docs/architecture.md](docs/architecture.md) | 架構：服務關係、資料存放位置、程式結構與慣例 |
| [docs/adr/](docs/adr/) | 架構決策紀錄：為什麼這樣設計 |

## 開發

```bash
cd aiplat && pip install --group dev    # ruff、mypy、pytest
ruff check .. && ruff format --check .. && mypy && pytest
python ../scripts/check_dags.py         # 需要另外安裝 Airflow，見腳本開頭
```

每次 push 都會由 GitHub Actions（`.github/workflows/ci.yml`）執行上面全部檢查，加上 `docker compose config` 與建置 aiplat 映像檔。
