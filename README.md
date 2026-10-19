# AI 平台安裝手冊（測試機）

## 開始之前

照順序做完，一台全新的 Ubuntu 26.04 + RTX 3050 6GB 機器就會和測試機相同：Ollama 跑聊天模型，LiteLLM 負責計費與限流，Open WebUI 是使用者介面，ComfyUI 負責繪圖與修圖，Prometheus 與 Grafana 負責監控。

- 需要跟本手冊一起提供的 `ai-platform` 資料夾，所有設定檔都在裡面。
- 帳號假設是 `pc`。如果不是，先把 `ai-platform/config/comfyui/comfyui.service` 裡的 `pc` 都改成你的帳號。
- 文中的 `機器IP` 請換成實際 IP，執行 `hostname -I` 可以看到。
- 不包含：Portainer、Pexels 圖片搜尋工具、自動比例繪圖工具、繪圖提示詞自訂指令、bge-m3 嵌入模型、同事使用說明、繪圖經過 LiteLLM。

| 項目 | 版本 |
| --- | --- |
| Ubuntu | 26.04 |
| NVIDIA 驅動 | 595.99.02（CUDA 13.2） |
| Docker | apt 的 `docker.io`、`docker-compose-v2` |
| NVIDIA Container Toolkit | 1.20.1 |
| Ollama | 0.40.0 |
| Open WebUI | 0.11.4 |
| LiteLLM | v1.103.1 |
| PostgreSQL | 16.15 |
| ComfyUI | v0.38.0（PyTorch cu130） |
| Prometheus | v3.15.0 |
| node_exporter | v1.12.1 |
| nvidia_gpu_exporter | 1.15.1 |
| Grafana | 13.2.4 |

裝好之後的三個入口：

| 服務 | 網址 | 登入 |
| --- | --- | --- |
| Open WebUI | `http://機器IP:8080` | 3.2 節建立的管理員 |
| LiteLLM 管理介面 | `http://機器IP:4000/ui` | `admin`，密碼是 `.env` 的 `LITELLM_MASTER_KEY` |
| Grafana | `http://機器IP:3000` | `admin`，密碼是 `.env` 的 `GRAFANA_ADMIN_PASSWORD` |

Ollama、PostgreSQL、Prometheus、ComfyUI 只在本機內部使用，區網連不到是正常的。

## 1. 系統準備

先裝好驅動、Docker 和讓容器使用 GPU 的工具，最後用一個測試容器確認 GPU 可用。

### 1.1 基本套件

```bash
sudo apt update
sudo apt install -y curl git python3-venv
```

### 1.2 NVIDIA 驅動

1. 開啟「軟體與更新」（在應用程式清單搜尋 Software & Updates），切到「其他驅動程式」分頁。
2. 選 **nvidia-driver-595**（標示 proprietary, tested 的項目），按「套用變更」。
3. 裝完重新開機，開啟終端機執行 `nvidia-smi`，看到 GPU 資訊就成功。

### 1.3 Docker

```bash
sudo apt install -y docker.io docker-compose-v2
sudo systemctl enable --now docker
sudo docker version
```

成功：同時顯示 Client 和 Server 兩段。不要改裝 Docker Desktop，它在 Linux 上跑在虛擬機裡，用不到 GPU。

### 1.4 NVIDIA Container Toolkit

讓 Docker 容器能使用 GPU。這個工具是手動安裝的，不會隨 apt 自動更新。先下載並核對：

```bash
mkdir -p ~/nvidia-ctk && cd ~/nvidia-ctk
curl -fLO https://github.com/NVIDIA/nvidia-container-toolkit/releases/download/v1.20.1/nvidia-container-toolkit_1.20.1_deb_amd64.tar.gz
curl -fLO https://github.com/NVIDIA/nvidia-container-toolkit/releases/download/v1.20.1/nvidia-container-toolkit_1.20.1_checksums.txt
sha256sum -c --ignore-missing nvidia-container-toolkit_1.20.1_checksums.txt && echo 檢查通過
```

成功：最後一行顯示「檢查通過」。沒有出現就不要繼續，刪掉檔案重新下載。

再安裝並測試：

```bash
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

成功：最後出現和 1.2 節相同的 GPU 表格，代表容器用得到 GPU。

## 2. 準備 ai-platform 資料夾

設定檔都已經在 `ai-platform` 資料夾裡，這一章只要放好資料夾、產生密碼。

### 2.1 放到家目錄

把跟本手冊一起提供的 `ai-platform` 資料夾放到家目錄，路徑是 `~/ai-platform`。之後的 `docker compose` 指令都要在這個資料夾裡執行。

```
ai-platform/
├── README.md                       本手冊
├── docker-compose.yml              所有服務（.env 也放在這一層）
├── config/
│   ├── litellm/
│   │   └── litellm-config.yaml     LiteLLM 的模型與規則
│   ├── prometheus/
│   │   └── prometheus.yml          監控的收集目標
│   ├── grafana/
│   │   ├── provisioning/datasources/
│   │   │   └── datasources.yml     Grafana 的資料來源
│   │   └── dashboards/             Grafana 儀表板（gpu.json、litellm.json、usage.json）
│   └── comfyui/
│       ├── comfyui.service         ComfyUI 開機自動啟動
│       └── workflows/
│           ├── workflow-draw.json  繪圖工作流程
│           └── workflow-edit.json  修圖工作流程
├── installer/                      一鍵部署腳本
├── training/
│   ├── scripts/                    訓練資料的匯出與轉檔腳本
│   └── data/                       訓練資料
└── docs/                           其他文件
```

### 2.2 產生 .env（所有密碼）

```bash
cd ~/ai-platform
(set -C; cat > .env) <<EOF
WEBUI_SECRET_KEY=$(openssl rand -hex 32)
LITELLM_MASTER_KEY=sk-$(openssl rand -hex 32)
LITELLM_SALT_KEY=sk-$(openssl rand -hex 32)
LITELLM_DB_PASSWORD=$(openssl rand -hex 32)
GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 16)
GRAFANA_DB_PASSWORD=$(openssl rand -hex 32)
EOF
chmod 600 .env
```

自動產生所有密碼，存成只有你的帳號讀得到的 `.env`。已經有 `.env` 時會顯示無法覆蓋的錯誤，不會蓋掉舊密碼。

> 請把 `.env` 另外備份。`LITELLM_SALT_KEY` 之後不能改，`.env` 遺失的話，資料庫裡加密的資料就解不開。

## 3. 啟動服務

先啟動聊天需要的四個服務，並馬上建立管理員；監控服務到第 7 章才啟動。

### 3.1 啟動主要服務

```bash
cd ~/ai-platform
sudo docker compose up -d ollama open-webui litellm litellm-db
sudo docker compose ps
```

第一次要下載數 GB。成功：四個服務都是 `running`，`litellm-db` 顯示 `healthy`。

### 3.2 馬上建立 Open WebUI 管理員

用瀏覽器開啟 `http://localhost:8080`，註冊第一個帳號，它會自動成為管理員。網頁打不開的話，等一分鐘再重新整理。

> 服務一啟動就要做這一步：建立管理員之前，區網任何人都能開這個網址，搶先註冊成管理員。

### 3.3 確認 LiteLLM

```bash
curl -sS http://localhost:4000/health/liveliness
```

成功：回傳 `"I'm alive!"`。出現連線錯誤通常是 LiteLLM 還在初始化，等 30 秒再試。

### 3.4 下載聊天模型

```bash
sudo docker compose exec ollama ollama pull qwen3:4b
sudo docker compose exec ollama ollama pull gemma3:4b
sudo docker compose exec ollama ollama list
```

成功：清單裡有這兩個模型。qwen3:4b 是文字模型（會思考、支援工具），gemma3:4b 看得懂圖片。

## 4. ComfyUI（繪圖與修圖）

ComfyUI 直接裝在主機上（不在 Docker 裡），用 systemd 開機自動啟動。

### 4.1 安裝

```bash
git clone https://github.com/comfyanonymous/ComfyUI.git ~/ComfyUI
cd ~/ComfyUI && git checkout v0.38.0
python3 -m venv venv
venv/bin/pip install torch torchvision torchaudio --extra-index-url https://download.pytorch.org/whl/cu130
venv/bin/pip install -r requirements.txt
venv/bin/pip freeze > ~/comfyui-packages.txt
```

下載 ComfyUI v0.38.0（出現 detached HEAD 的提示是正常的），建立獨立的 Python 環境並安裝套件，最後把實際裝好的版本記錄在 `~/comfyui-packages.txt`。

### 4.2 下載繪圖模型

```bash
curl -fL -o ~/ComfyUI/models/checkpoints/sd_xl_base_1.0_0.9vae.safetensors \
  https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0_0.9vae.safetensors
mkdir -p ~/ComfyUI/models/upscale_models
curl -fL -o ~/ComfyUI/models/upscale_models/RealESRGAN_x4plus.pth \
  https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth
ls -lh ~/ComfyUI/models/checkpoints/*.safetensors ~/ComfyUI/models/upscale_models/*.pth
```

下載 SDXL 繪圖模型（Stability AI 官方，OpenRAIL++-M 授權）和 Real-ESRGAN 放大模型（BSD-3-Clause，可商用）。成功：兩個檔案大小約 6.5G 和 64M。

### 4.3 開機自動啟動

```bash
sudo cp ~/ai-platform/config/comfyui/comfyui.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now comfyui
curl -sS http://172.17.0.1:8188/system_stats
```

成功：回傳一段包含 GPU 資訊的 JSON；出現連線錯誤就等 10 秒再試。ComfyUI 沒有帳號密碼，所以只開放給本機和容器，區網連不到是正常的。

## 5. LiteLLM 設定

LiteLLM 的規則和金鑰存在它的資料庫裡，要在管理介面設定。用瀏覽器開啟 `http://127.0.0.1:4000/ui`，帳號 `admin`，密碼用這行指令查：

```bash
grep '^LITELLM_MASTER_KEY=' ~/ai-platform/.env | cut -d= -f2
```

### 5.1 預設額度規則 member-default

左側 **Budgets** → **Create Budget**：

| 欄位 | 值 |
| --- | --- |
| Budget ID | `member-default`（名稱不能改） |
| Max Budget | `10` |
| Reset Budget（Budget Duration） | `7d` |
| Tokens per minute (TPM) | `80000` |
| Requests per minute (RPM) | `10` |

儲存後點開 `member-default`，下次歸零時間應該是台灣時間星期一 0:00。如果顯示星期一早上 8 點，執行 `cd ~/ai-platform && sudo docker compose restart litellm`，再把 Budget Duration 重新儲存一次。

### 5.2 Open WebUI 專用金鑰

左側 **Virtual Keys** → **Create New Key**：

- Key Name：`open-webui`
- Key Type：AI APIs
- Team：不選
- 展開進階設定，Max Parallel Requests：`1000`

複製畫面上的金鑰（`sk-` 開頭），6.2 節會用到。接著把下面指令裡的「剛才複製的金鑰」換掉再執行，讓這把金鑰套用 member-default：

```bash
cd ~/ai-platform
KEY=$(grep '^LITELLM_MASTER_KEY=' .env | cut -d= -f2)
curl -sS -X POST http://localhost:4000/key/update \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"key": "剛才複製的金鑰", "end_user_budget_id": "member-default"}' | python3 -m json.tool
unset KEY
```

成功：回傳一段 JSON，裡面沒有 `error`。

### 5.3 mist 團隊

1. **Teams** → **Create New Team**，Team Name 填 `mist`。
2. 團隊的 **Member Permissions**：勾選 `/key/generate`（成員預設不能建立金鑰）。

### 5.4 邀請 API 使用者

只用聊天的人不需要這一步，在 Open WebUI 建帳號就好（6.8 節）。

1. **Internal Users** → **Invite User**：填 email（與 Open WebUI 帳號相同、全小寫），角色選 Internal User，Team 選 `mist`。
2. 複製邀請連結（7 天內有效），把連結裡的 `127.0.0.1` 換成 `機器IP` 再傳給對方。
3. 對方打開連結設定密碼、登入後，到 **Virtual Keys** 建立金鑰：Team 一定要選 `mist`，限制欄位留空。

已有 LiteLLM 帳號、但不在團隊裡的人：到團隊的 **Members** → **Add Member**，角色選 user。Add Member 不能用來邀請新的人，它不會產生邀請連結，對方會無法登入。

## 6. Open WebUI 設定

以下都在 Open WebUI 的「設定 → 管理員」，每一頁改完都要按右下角的「儲存」。

### 6.1 系統 → 驗證

- 新註冊使用者：關閉（帳號改由管理員建立，見 6.8 節）
- API 金鑰：開啟
- API 金鑰端點限制：開啟，允許的端點填 `/api/chat/completions,/api/v1/chat/completions,/api/models,/api/v1/models`

### 6.2 AI → 連線

- Ollama API：關閉（所有請求都要經過 LiteLLM）
- OpenAI API：開啟，只保留一條連線，其他連線刪除。按齒輪圖示設定：
    - URL：`http://litellm:4000/v1`
    - 驗證：Bearer，金鑰填 5.2 節的 open-webui 金鑰
    - 前置 ID：留空
    - 供應商：保持預設，不要選 LiteLLM
    - API 類型：對話續寫；模型 IDs：留空；轉送 Cookie：關閉；HTTP 標頭：留空
- 直接連線：關閉
- 快取基礎模型清單：關閉

### 6.3 AI → 模型

qwen3:4b 和 gemma3:4b 都要設定：

- 可見度：公開
- 進階參數「函式呼叫」：舊版（預設的原生模式會讓 4B 模型拒答）
- 能力「使用量」：勾選（沒勾的話用量會一律是 0）

gemma3:4b 另外要取消「內建工具」、勾選「視覺」。另外建議關閉 Arena Model。

### 6.4 體驗 → 介面

- 關閉：網路搜尋查詢生成、標籤生成、跟進內容產生（背景任務也會佔用額度並計費）
- 任務模型：不設定

### 6.5 工具 → 網路搜尋

- 網路搜尋：開啟；網路搜尋確認：開啟
- 引擎：DDGS；DDGS 後端：DuckDuckGo
- 搜尋結果數量：3

### 6.6 體驗 → 圖片（繪圖）

- 圖片生成：開啟；引擎：ComfyUI；基礎網址：`http://host.docker.internal:8188`
- 模型：`sd_xl_base_1.0_0.9vae.safetensors`
- 圖片尺寸：`1344x768`（橫）或 `768x1344`（直）
- 迭代步數：25
- 圖片提示詞生成：開啟
- ComfyUI 工作流程：上傳 `~/ai-platform/config/comfyui/workflows/workflow-draw.json`
- 節點對應（預設是空的，要手動填）：`text:6`、`ckpt_name:4`、`width:5`、`height:5`、`steps:3`、`seed:3`

### 6.7 體驗 → 圖片（編輯圖片）

- 圖片編輯：開啟；引擎：ComfyUI；基礎網址：`http://host.docker.internal:8188`
- API 金鑰、模型、圖片尺寸：留空
- ComfyUI 工作流程：上傳 `~/ai-platform/config/comfyui/workflows/workflow-edit.json`
- 節點對應：`image:13`、`text:6`；model、width、height 留空。欄位名稱必須是 `text`，不是預設的 `prompt`，填錯會畫出無意義的紋理

### 6.8 建立使用者

「管理員控制台 → 使用者 → 新增使用者」，角色選「使用者」，email 一律小寫。這個人也要用 API 的話，email 要和 5.4 節邀請時填的相同。

## 7. 監控（Prometheus + Grafana）

Prometheus 每 15 秒收集主機、GPU 和 LiteLLM 的數據，Grafana 畫成圖表；每個人的用量由 Grafana 直接讀 LiteLLM 的資料庫。

### 7.1 /metrics 專用金鑰

```bash
cd ~/ai-platform
KEY=$(grep '^LITELLM_MASTER_KEY=' .env | cut -d= -f2)
curl -sS -X POST http://localhost:4000/key/generate \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"key_alias": "prometheus-metrics", "allowed_routes": ["/metrics", "/metrics/"]}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['key'], end='')" > config/prometheus/litellm-metrics.key
unset KEY
sudo chown 65534:65534 config/prometheus/litellm-metrics.key
sudo chmod 400 config/prometheus/litellm-metrics.key
sudo head -c 3 config/prometheus/litellm-metrics.key; echo
```

產生一把只能讀取監控數據的金鑰，存成檔案給 Prometheus 用。成功：最後一行顯示 `sk-`。

### 7.2 資料庫唯讀帳號

```bash
cd ~/ai-platform
PW=$(grep '^GRAFANA_DB_PASSWORD=' .env | cut -d= -f2)
sudo docker compose exec -T litellm-db psql -U litellm -d litellm -v ON_ERROR_STOP=1 -v pw="$PW" <<'SQL'
CREATE ROLE grafana_ro LOGIN PASSWORD :'pw';
GRANT CONNECT ON DATABASE litellm TO grafana_ro;
GRANT USAGE ON SCHEMA public TO grafana_ro;
GRANT SELECT ON "LiteLLM_SpendLogs", "LiteLLM_DailyEndUserSpend", "LiteLLM_DailyUserSpend",
  "LiteLLM_DailyTeamSpend", "LiteLLM_EndUserTable", "LiteLLM_BudgetTable", "LiteLLM_TeamTable" TO grafana_ro;
GRANT SELECT (user_id, user_email, user_alias, team_id) ON "LiteLLM_UserTable" TO grafana_ro;
SQL
unset PW
```

建立 Grafana 專用的唯讀帳號，只開放用量相關的表格。成功：依序顯示 `CREATE ROLE` 和四行 `GRANT`。

### 7.3 啟動監控服務

```bash
cd ~/ai-platform
sudo docker compose config --quiet
sudo docker compose up -d
sudo docker compose ps
```

Grafana 第一次啟動要能連上網路，才能下載 PostgreSQL 外掛。成功：`config` 那行沒有輸出，prometheus、node-exporter、gpu-exporter、grafana 都是 `running`；原本的四個服務不會重啟。

等 15 秒以上，再確認三個收集目標：

```bash
sudo docker compose exec prometheus wget -qO- http://localhost:9090/api/v1/targets \
  | python3 -c "import sys, json; [print(t['labels']['job'], t['health'], t['lastError']) for t in json.load(sys.stdin)['data']['activeTargets']]"
```

成功：node、gpu、litellm 三行都是 `up`。

### 7.4 匯入儀表板

用瀏覽器開啟 `http://127.0.0.1:3000`，帳號 `admin`，密碼用這行指令查：

```bash
grep '^GRAFANA_ADMIN_PASSWORD=' ~/ai-platform/.env | cut -d= -f2
```

左側 **Dashboards** → **New** → **Import**，把 `~/ai-platform/config/grafana/dashboards/` 裡的 JSON 檔拖曳上去，按 **Load** 再按 **Import**。三個檔案各做一次：

| 檔案 | 內容 |
| --- | --- |
| `gpu.json` | GPU 使用率、顯存、溫度、功耗，以及 CPU、記憶體、硬碟剩餘空間 |
| `litellm.json` | 請求數、失敗數、token、金額、回應時間、依狀態碼分的失敗請求 |
| `usage.json` | 聊天與 API 使用者的用量、每日金額與 token、本週結算 |

LiteLLM 相關的圖表要先在 Open WebUI 聊過幾則訊息才會有數據。

## 8. 常見問題

- **服務沒起來或回應錯誤**：看該服務的紀錄，例如 `cd ~/ai-platform && sudo docker compose logs --tail 50 litellm`，把 `litellm` 換成 `open-webui`、`ollama` 等服務名稱。
- **ComfyUI 連不到**：`systemctl status comfyui` 看狀態，`sudo journalctl -u comfyui -n 50` 看紀錄。
- **LiteLLM 改了規則沒生效**：有快取，最多等一分鐘左右。
- **Grafana 某個圖表一直空白**：通常是指標名稱不同，特別是 GPU 的部分。左側選 **Explore**，資料來源選 Prometheus，輸入 `nvidia_smi_` 或 `node_` 看自動完成的名稱，再回儀表板點圖表標題 → **Edit**，換掉查詢後儲存。
