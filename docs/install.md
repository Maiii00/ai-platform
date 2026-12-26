# 安裝與初始設定

在一台 Ubuntu + NVIDIA GPU 的機器上，從零開始架好所有服務。之後的指令都在 `~/ai-platform` 執行。

## 1. 系統準備

```bash
sudo apt update
sudo apt install -y curl git python3-venv docker.io docker-compose-v2 ubuntu-drivers-common
sudo systemctl enable --now docker
sudo ubuntu-drivers install
```

重新開機後，`nvidia-smi` 顯示 GPU 資訊即成功。

**NVIDIA Container Toolkit**（讓容器使用 GPU）

```bash
mkdir -p ~/nvidia-ctk && cd ~/nvidia-ctk
curl -fLO https://github.com/NVIDIA/nvidia-container-toolkit/releases/download/v1.20.1/nvidia-container-toolkit_1.20.1_deb_amd64.tar.gz
curl -fLO https://github.com/NVIDIA/nvidia-container-toolkit/releases/download/v1.20.1/nvidia-container-toolkit_1.20.1_checksums.txt
sha256sum -c --ignore-missing nvidia-container-toolkit_1.20.1_checksums.txt && echo 檢查通過
tar -xzf nvidia-container-toolkit_1.20.1_deb_amd64.tar.gz
cd release-v1.20.1-stable/packages/ubuntu18.04/amd64
sudo apt install -y \
  ./libnvidia-container1_1.20.1-1_amd64.deb \
  ./libnvidia-container-tools_1.20.1-1_amd64.deb \
  ./nvidia-container-toolkit-base_1.20.1-1_amd64.deb \
  ./nvidia-container-toolkit_1.20.1-1_amd64.deb
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
sudo docker run --rm --gpus all ubuntu nvidia-smi
```

成功：顯示「檢查通過」，最後一行印出和 `nvidia-smi` 相同的 GPU 表格。

## 2. 資料夾與密碼

把 `ai-platform` 資料夾放到 `~/ai-platform`，之後的指令都在這個資料夾執行。裡面有 `docker-compose.yml`（所有服務）、`config/`（設定檔與 Dockerfile）、`aiplat/`（aip 指令）、`airflow/dags/`（訓練與知識庫管線）、`training/`（任務設定、資料、產物）、`rag/`（知識庫，一個資料夾一個）。

產生所有密碼與路徑設定：

```bash
cd ~/ai-platform
(set -C; cat > .env) <<EOF
WEBUI_SECRET_KEY=$(openssl rand -hex 32)
LITELLM_MASTER_KEY=sk-$(openssl rand -hex 32)
LITELLM_SALT_KEY=sk-$(openssl rand -hex 32)
GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 16)
POSTGRES_PASSWORD=$(openssl rand -hex 32)
LITELLM_DB_PASSWORD=$(openssl rand -hex 32)
MLFLOW_DB_PASSWORD=$(openssl rand -hex 32)
AIRFLOW_DB_PASSWORD=$(openssl rand -hex 32)
GRAFANA_DB_PASSWORD=$(openssl rand -hex 32)
AIRFLOW_JWT_SECRET=$(openssl rand -hex 32)
AIRFLOW_FERNET_KEY=$(openssl rand -base64 32)
AIRFLOW_UID=$(id -u)
DOCKER_GID=$(getent group docker | cut -d: -f3)
TRAINING_DIR=$HOME/ai-platform/training
RAG_DIR=$HOME/ai-platform/rag
COMFYUI_DIR=$HOME/ComfyUI
EOF
chmod 600 .env
```

每個變數的用途見 `.env.example`。已經有 `.env` 時不會覆蓋；舊的 `.env` 缺少某個值時，`docker compose` 會直接指出要補哪一個（例如 `TRAINING_DIR`）。`.env` 要另外備份，`LITELLM_SALT_KEY` 之後不能改。

## 3. 啟動服務

```bash
sudo docker compose up -d ollama open-webui litellm postgres
sudo docker compose ps
curl -sS http://localhost:4000/health/liveliness
sudo docker compose exec ollama ollama pull qwen3:4b
```

用 `ollama pull` 下載 `config/litellm/litellm-config.yaml` 裡列出的每個模型（上面以 qwen3:4b 為例）。成功：四個服務都是 `running`（postgres 是 `healthy`），LiteLLM 回傳 `"I'm alive!"`。啟動後馬上開 `http://localhost:8080` 註冊第一個帳號，它會成為管理員。

## 4. ComfyUI

```bash
mkdir -p ~/ComfyUI/models/checkpoints ~/ComfyUI/models/upscale_models
curl -fL -o ~/ComfyUI/models/checkpoints/sd_xl_base_1.0_0.9vae.safetensors \
  https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0_0.9vae.safetensors
curl -fL -o ~/ComfyUI/models/upscale_models/RealESRGAN_x4plus.pth \
  https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth
cd ~/ai-platform
sudo docker compose up -d --build comfyui
sudo docker compose exec comfyui ls /app/models/checkpoints
```

模型放在主機的 `COMFYUI_DIR`，掛進容器使用。第一次 build 要 10 分鐘以上。成功：列出 SDXL 模型檔。ComfyUI 只給其他容器用 `http://comfyui:8188` 連線。

## 5. LiteLLM 設定

```bash
python3 scripts/setup_litellm.py
```

腳本會建立三樣東西，重跑只會補上缺少的部分：

- 額度規則 `member-default`（與 `litellm-config.yaml` 的 `max_end_user_budget_id` 相同）：每 7 天 10 元、TPM 80000、RPM 10。歸零時間依 `litellm-config.yaml` 的 `timezone` 計算，不對時執行 `sudo docker compose restart litellm`，再到 LiteLLM UI 的 Budgets 重新儲存一次。
- Open WebUI 用的金鑰：只顯示這一次，第 6 章要用。
- Prometheus 監控金鑰：寫進 `config/prometheus/litellm-metrics.key`，再照輸出的 `sudo chown` 指令交給 Prometheus。

以下在 `http://127.0.0.1:4000/ui` 設定：

- **團隊**：Teams → Create New Team（名稱自訂），Member Permissions 勾選 `/key/generate`。
- **API 使用者**：Internal Users → Invite User，email 與 Open WebUI 相同，Team 選上面的團隊；邀請連結的 `127.0.0.1` 換成機器 IP 再傳給對方，對方登入後自行在 Virtual Keys 建立金鑰。

## 6. Open WebUI 設定

在「設定 → 管理員」，每頁改完按「儲存」。

- **系統 → 驗證**：新註冊使用者關閉；API 金鑰開啟；端點限制開啟，填 `/api/chat/completions,/api/v1/chat/completions,/api/models,/api/v1/models,/api/v1/files,/api/v1/knowledge`（後兩個給知識庫管線上傳語料）。
- **AI → 連線**：Ollama API 關閉。OpenAI API 只留一條：URL `http://litellm:4000/v1`、驗證 Bearer 填 open-webui 金鑰、API 類型「對話續寫」、供應商保持預設（不選 LiteLLM），其他欄位留空。直接連線、快取基礎模型清單關閉。
- **AI → 模型**：每個模型設為公開、函式呼叫選「舊版」、勾選能力「使用量」。看得懂圖片的模型（例如 gemma3:4b）另外取消「內建工具」、勾選「視覺」。關閉 Arena Model。
- **體驗 → 介面**：關閉網路搜尋查詢生成、標籤生成、跟進內容產生；檢索查詢生成開啟，任務模型選「目前模型」，提示詞見 [pipelines.md](pipelines.md) 的 10.3 節。
- **文件**：見 [pipelines.md](pipelines.md) 的 10.3 節。
- **工具 → 網路搜尋**：開啟，並開啟搜尋確認；引擎 DDGS（DuckDuckGo）；結果數量 3。
- **體驗 → 圖片（繪圖）**：引擎 ComfyUI、網址 `http://comfyui:8188`、模型 `sd_xl_base_1.0_0.9vae.safetensors`、尺寸 `1344x768` 或 `768x1344`、步數 25、圖片提示詞生成開啟。上傳 `config/comfyui/workflows/workflow-draw.json`，節點對應 `text:6`、`ckpt_name:4`、`width:5`、`height:5`、`steps:3`、`seed:3`。
- **體驗 → 圖片（編輯）**：引擎 ComfyUI、網址同上，金鑰、模型、尺寸留空。上傳 `workflow-edit.json`，節點對應 `image:13`、`text:6`（欄位名是 `text`，不是預設的 `prompt`）。
- **建立使用者**：管理員控制台 → 使用者 → 新增，角色「使用者」，email 全小寫。要用 API 的人，email 要和 LiteLLM 邀請的相同。

## 7. 監控（Prometheus + Grafana）

### 7.1 資料庫唯讀帳號

Grafana 讀用量用的唯讀帳號（Prometheus 金鑰已在第 5 章建立）：

```bash
PW=$(grep '^GRAFANA_DB_PASSWORD=' .env | cut -d= -f2)
sudo docker compose exec -T postgres psql -U postgres -d litellm -v pw="$PW" < config/postgres/grafana-ro.sql
unset PW
```

成功：依序顯示 `CREATE ROLE` 和四行 `GRANT`。

### 7.2 啟動與儀表板

```bash
sudo docker compose config --quiet
sudo docker compose up -d
```

成功：`config` 沒有輸出，所有服務都是 `running`（mlflow 與 Airflow 也會一起啟動）。Grafana 第一次啟動要能連網下載 PostgreSQL 外掛。

在 Grafana 的 **Explore** 選 Prometheus，查詢 `up`，node、gpu、litellm 都是 `1`。儀表板會自動載入到「AI 平台」資料夾：`gpu.json`（GPU 與主機）、`litellm.json`（請求、token、金額、回應時間）、`usage.json`（每位使用者的用量）。要修改就改 `config/grafana/dashboards/` 的 JSON，再執行 `sudo docker compose restart grafana`。之前手動匯入過的，用 `sudo docker compose logs grafana | grep -i provisioning` 確認沒有錯誤；有衝突就在 Grafana 刪掉手動匯入的那份再重啟。LiteLLM 相關圖表要有人聊過天才有資料。

## 8. MLflow

`curl -sS http://127.0.0.1:5000/health` 回傳 `OK` 即正常。訓練紀錄存在 PostgreSQL 的 `mlflow` 資料庫，模型檔案存在 volume `mlflow-artifacts`。
