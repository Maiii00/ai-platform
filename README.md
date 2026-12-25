# AI 平台安裝手冊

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
| Open WebUI | `http://機器IP:8080` | 第 3 章建立的管理員 |
| LiteLLM | `http://機器IP:4000/ui` | `admin`／`.env` 的 `LITELLM_MASTER_KEY` |
| Grafana | `http://機器IP:3000` | `admin`／`.env` 的 `GRAFANA_ADMIN_PASSWORD` |
| MLflow | `http://127.0.0.1:5000` | 無 |
| Airflow | `http://127.0.0.1:8081` | `admin`／9.1 節的密碼 |

MLflow 與 Airflow 只限本機，從別台電腦用 `ssh -L 8081:127.0.0.1:8081 帳號@機器IP` 轉送後開啟。查 `.env` 裡的值：`grep '^名稱=' ~/ai-platform/.env | cut -d= -f2`。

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

已經有 `.env` 時不會覆蓋。`.env` 要另外備份，`LITELLM_SALT_KEY` 之後不能改。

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

在 `http://127.0.0.1:4000/ui` 設定。

- **額度規則**：Budgets → Create Budget，Budget ID `member-default`（與 `litellm-config.yaml` 的 `max_end_user_budget_id` 相同）、Max Budget `10`、Budget Duration `7d`、TPM `80000`、RPM `10`。歸零時間依 `litellm-config.yaml` 的 `timezone` 計算，不對時執行 `sudo docker compose restart litellm` 再重新儲存一次。
- **Open WebUI 金鑰**：Virtual Keys → Create New Key，Key Name `open-webui`、Key Type AI APIs、Team 不選、Max Parallel Requests `1000`。複製金鑰後套用額度規則：

```bash
KEY=$(grep '^LITELLM_MASTER_KEY=' .env | cut -d= -f2)
curl -sS -X POST http://localhost:4000/key/update \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"key": "剛才複製的金鑰", "end_user_budget_id": "member-default"}' | python3 -m json.tool
unset KEY
```

- **團隊**：Teams → Create New Team（名稱自訂），Member Permissions 勾選 `/key/generate`。
- **API 使用者**：Internal Users → Invite User，email 與 Open WebUI 相同，Team 選上面的團隊；邀請連結的 `127.0.0.1` 換成機器 IP 再傳給對方，對方登入後自行在 Virtual Keys 建立金鑰。

## 6. Open WebUI 設定

在「設定 → 管理員」，每頁改完按「儲存」。

- **系統 → 驗證**：新註冊使用者關閉；API 金鑰開啟；端點限制開啟，填 `/api/chat/completions,/api/v1/chat/completions,/api/models,/api/v1/models,/api/v1/files,/api/v1/knowledge`（後兩個給知識庫管線上傳語料）。
- **AI → 連線**：Ollama API 關閉。OpenAI API 只留一條：URL `http://litellm:4000/v1`、驗證 Bearer 填 open-webui 金鑰、API 類型「對話續寫」、供應商保持預設（不選 LiteLLM），其他欄位留空。直接連線、快取基礎模型清單關閉。
- **AI → 模型**：每個模型設為公開、函式呼叫選「舊版」、勾選能力「使用量」。看得懂圖片的模型（例如 gemma3:4b）另外取消「內建工具」、勾選「視覺」。關閉 Arena Model。
- **體驗 → 介面**：關閉網路搜尋查詢生成、標籤生成、跟進內容產生；檢索查詢生成開啟，任務模型選「目前模型」，提示詞見 10.3 節。
- **文件**：見 10.3 節。
- **工具 → 網路搜尋**：開啟，並開啟搜尋確認；引擎 DDGS（DuckDuckGo）；結果數量 3。
- **體驗 → 圖片（繪圖）**：引擎 ComfyUI、網址 `http://comfyui:8188`、模型 `sd_xl_base_1.0_0.9vae.safetensors`、尺寸 `1344x768` 或 `768x1344`、步數 25、圖片提示詞生成開啟。上傳 `config/comfyui/workflows/workflow-draw.json`，節點對應 `text:6`、`ckpt_name:4`、`width:5`、`height:5`、`steps:3`、`seed:3`。
- **體驗 → 圖片（編輯）**：引擎 ComfyUI、網址同上，金鑰、模型、尺寸留空。上傳 `workflow-edit.json`，節點對應 `image:13`、`text:6`（欄位名是 `text`，不是預設的 `prompt`）。
- **建立使用者**：管理員控制台 → 使用者 → 新增，角色「使用者」，email 全小寫。要用 API 的人，email 要和 LiteLLM 邀請的相同。

## 7. 監控（Prometheus + Grafana）

### 7.1 監控用金鑰與資料庫唯讀帳號

```bash
KEY=$(grep '^LITELLM_MASTER_KEY=' .env | cut -d= -f2)
curl -sS -X POST http://localhost:4000/key/generate \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"key_alias": "prometheus-metrics", "allowed_routes": ["/metrics", "/metrics/"]}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['key'], end='')" > config/prometheus/litellm-metrics.key
unset KEY
sudo chown 65534:65534 config/prometheus/litellm-metrics.key
sudo chmod 400 config/prometheus/litellm-metrics.key
sudo head -c 3 config/prometheus/litellm-metrics.key; echo

PW=$(grep '^GRAFANA_DB_PASSWORD=' .env | cut -d= -f2)
sudo docker compose exec -T postgres psql -U postgres -d litellm -v ON_ERROR_STOP=1 -v pw="$PW" <<'SQL'
CREATE ROLE grafana_ro LOGIN PASSWORD :'pw';
GRANT CONNECT ON DATABASE litellm TO grafana_ro;
GRANT USAGE ON SCHEMA public TO grafana_ro;
GRANT SELECT ON "LiteLLM_SpendLogs", "LiteLLM_DailyEndUserSpend", "LiteLLM_DailyUserSpend",
  "LiteLLM_DailyTeamSpend", "LiteLLM_EndUserTable", "LiteLLM_BudgetTable", "LiteLLM_TeamTable" TO grafana_ro;
GRANT SELECT (user_id, user_email, user_alias, team_id) ON "LiteLLM_UserTable" TO grafana_ro;
SQL
unset PW
```

成功：金鑰檔開頭是 `sk-`；SQL 依序顯示 `CREATE ROLE` 和四行 `GRANT`。

### 7.2 啟動並匯入儀表板

```bash
sudo docker compose config --quiet
sudo docker compose up -d
```

成功：`config` 沒有輸出，所有服務都是 `running`（mlflow 與 Airflow 也會一起啟動）。Grafana 第一次啟動要能連網下載 PostgreSQL 外掛。

在 Grafana 的 **Explore** 選 Prometheus，查詢 `up`，node、gpu、litellm 都是 `1`。接著 **Dashboards → New → Import**，匯入 `config/grafana/dashboards/` 的 `gpu.json`（GPU 與主機）、`litellm.json`（請求、token、金額、回應時間）、`usage.json`（每位使用者的用量）。LiteLLM 相關圖表要有人聊過天才有資料。

## 8. MLflow

`curl -sS http://127.0.0.1:5000/health` 回傳 `OK` 即正常。訓練紀錄存在 PostgreSQL 的 `mlflow` 資料庫，模型檔案存在 volume `mlflow-artifacts`。

## 9. 訓練管線（Airflow）

`training/tasks/` 每個 `<任務>.yaml` 會產生兩個 DAG：`train_<任務>` 負責訓練與上線，`rollback_<任務>` 負責切換版本（任務名的 `-` 會換成 `_`）。範例任務是 `sdxl-prompt`。實際工作在 `ai-platform-aiplat` 與 `ai-platform-trainer`（GPU）兩個映像檔起的一次性容器裡執行。

```
preprocess → stop_ollama → train_0..N ─┬→ start_ollama ─┐
                                        └→ gate ─────────┴→ deploy
```

訓練期間 Ollama 會停止，`start_ollama` 不論訓練成功或失敗都會把它啟回來。`gate` 在新模型的 eval_loss 沒有比線上版本好時停止；`deploy` 建立 `<ollama_model>:vN` 並測試，通過才把 `:latest` 指過去，N 是 MLflow Registry 的版本號。

### 9.1 第一次設定

```bash
sudo docker compose --profile tools build aiplat trainer
sudo docker compose --profile tools run --rm --user 0 trainer chown -R "$(id -u):$(id -g)" /hf-cache
sudo docker compose up -d airflow-apiserver airflow-scheduler airflow-dag-processor
sudo docker compose exec airflow-apiserver cat /opt/airflow/auth/passwords.json
```

依序是：build 兩個工作映像檔、把模型快取交給自己的帳號、啟動 Airflow、顯示 `admin` 的密碼。登入後打開 `train_<任務>` 和 `rollback_<任務>` 的開關（新 DAG 預設暫停）。

### 9.2 日常使用

| 想做的事 | 做法 |
| --- | --- |
| 跑完整一輪 | `train_<任務>` 按 ▶ |
| 要求進步多少才上線 | 觸發時把 `min_improvement` 填成 `0.02`（相對改善 2%） |
| 用舊資料集重訓 | 觸發時把 `dataset` 填成 `training/data/<任務>/datasets/` 裡的 hash |
| 改參數、試多組參數 | 改 `training/tasks/<任務>.yaml` 的 `train:`；`sweep:` 每多一行就多訓練一次，閘門挑 eval_loss 最低的 |
| 重抽驗證集 | 刪掉 `training/data/<任務>/eval.jsonl` |
| 新增訓練任務 | `training/tasks/` 加一個 yaml，資料放 `training/data/<任務>/` |
| 定期重訓 | `airflow/dags/training.py` 的 `schedule=None` 改成 cron，例如 `"0 3 * * 0"` |
| 看線上是哪一版 | `sudo docker compose exec ollama ollama list`，`:latest` 和哪個 `:vN` 的 ID 相同就是哪一版 |
| 回滾 | `rollback_<任務>` 按 ▶ 填 `v2`（留空只列出版本），或 `sudo docker compose run --rm aiplat aip rollback --task <任務> --to v2` |
| 停止訓練、查失敗原因 | train task → Mark as failed；點 task 看 Logs |

## 10. 知識庫管線（RAG）

`rag/` 底下一個資料夾就是一個知識庫，設定都在 `rag/<知識庫>/kb.yaml`。每個知識庫產生兩個 DAG：`rag_<知識庫>` 從抓資料到上線，`rag_<知識庫>_rollback` 切換版本。範例是 `pokemon`，給「寶可夢助手」（模型 ID `1`）用。

```
[來源 dex:    fetch → build → validate] ┐
[來源 battle: fetch → build → validate] ┴→ cleanup → index → stage → eval → gate → promote
```

- **fetch / build / validate**：每個來源抓資料、轉成中文 Markdown、依規則檢查，凍結成以內容 hash 命名的版本（內容沒變就沿用）。
- **cleanup**：保留線上版本、最新候選版與最近 `keep` 個上線過的版本，其他版本的知識庫與只有它們用到的檔案都刪掉。
- **index**：各來源的版本合成知識庫版本，在 Open WebUI 建立「標題 @版本」知識庫；其他版本已經上傳過、內容一樣的檔案直接沿用，只上傳新的或改過的。權限照抄正式模型目前的知識庫。中斷後重跑會從缺的檔案接著做。版本已在線上就略過後面所有步驟。
- **stage**：`<模型>-staging` = 正式模型的設定 + 新知識庫，只有管理員看得到。
- **eval**：用 staging 跑 `eval/questions.jsonl`，結果記到 MLflow 實驗 `rag-eval`。
- **gate**：有題目呼叫失敗、必過題沒過、低於 `min_score`、比線上低超過 `tolerance`，任一項就停止。
- **promote**：正式模型換成新知識庫，寫入 `data/releases.json`。

```
rag/pokemon/
├── kb.yaml     來源、模型、評測、閘門
├── scripts/    抓資料、轉語料
├── eval/       questions.jsonl、run_eval.py、results/
├── cache/      PokéAPI 快取
├── build/      build 產出（dex/、battle/、dex.jsonl、type-chart.json）
└── data/       sources/<來源>/<hash>/、versions/<版本>.json、current、releases.json
```

`cache/`、`build/`、`data/`、`eval/results/` 不進 git，可由管線重新產生。

### 10.1 第一次設定

1. `sudo docker compose exec ollama ollama pull bge-m3`，再依 6 節與 10.3 節設定 Open WebUI。
2. 用管理員帳號在 Open WebUI「設定 → 帳號 → API 金鑰」建立 `sk-` 金鑰，然後：

```bash
read -rsp "API key: " K && echo && printf 'OPENWEBUI_API_KEY=%s\n' "$K" >> .env && unset K
sudo docker compose --profile tools build aiplat
sudo docker compose up -d airflow-apiserver airflow-scheduler airflow-dag-processor
```

3. 在 Airflow 打開 `rag_pokemon`、`rag_pokemon_rollback` 的開關。

### 10.2 日常使用

| 想做的事 | 做法 |
| --- | --- |
| 更新知識庫 | `rag_<知識庫>` 按 ▶。第一次上傳 4000 多個檔案約 20～60 分鐘，評測約 10 分鐘 |
| 定期更新 | `kb.yaml` 的 `schedule` 填 cron，例如 `"0 4 * * 1"` |
| 調整閘門 | `kb.yaml` 的 `gate`（`min_score`、`tolerance`、`must_pass`） |
| 加評測題目 | `eval/questions.jsonl`，格式見 `run_eval.py` 開頭 |
| 手動評測 | `cd rag/pokemon/eval && read -rs OPENWEBUI_API_KEY && export OPENWEBUI_API_KEY && python3 run_eval.py --model 1 --mlflow http://127.0.0.1:5000` |
| 單獨跑一步 | `sudo docker compose run --rm aiplat aip rag build --kb pokemon --source dex`；知識庫步驟是 `aip rag index --kb pokemon`，stage、eval、gate、promote 同理 |
| 看版本、回滾 | `rag_<知識庫>_rollback` 按 ▶ 填版本（留空只列出），或 `sudo docker compose run --rm aiplat aip rag rollback --kb pokemon --to <版本>` |
| 清理舊版本 | DAG 每次會先跑 cleanup，保留線上版本、最新候選版與最近 `keep` 個上線過的版本，其他知識庫與只有它們用到的檔案都刪掉。手動預覽：`sudo docker compose run --rm aiplat aip rag cleanup --kb pokemon --dry-run` |
| 接管手動建立的知識庫 | 先跑 fetch、build、validate，再 `sudo docker compose run --rm aiplat aip rag adopt --kb pokemon --knowledge <知識庫ID>`，一致時加 `--confirm`；之後語料沒變就不會重新上傳 |
| 建立分數基準 | adopt 之後，或改了 `eval/questions.jsonl` 之後，執行 `sudo docker compose run --rm aiplat aip rag baseline --kb pokemon`（約 10 分鐘），gate 才會拿線上分數比較 |
| 新增語料來源 | `kb.yaml` 的 `sources` 加一項 |
| 新增知識庫 | 照 `rag/pokemon/` 的結構建一個資料夾，改 `kb.yaml`、`scripts/`、題目 |

### 10.3 Open WebUI 的 RAG 設定

- **管理員設定 → 文件**：嵌入用 Ollama `bge-m3`、網址 `http://ollama:11434`、並行數 4（要和 `kb.yaml` 的 `upload_workers` 一致）；混合搜尋開啟、BM25 權重 0（BM25 用空白斷詞，對中文無效）、增強混合搜尋文字關閉；重新排序模型 `BAAI/bge-reranker-v2-m3`；Top K 5、Top K Reranker 50、相關度門檻 0；Markdown 標題切分開啟；區塊大小 1000、重疊 100。RAG 範本：

```
### Task
Answer the user's question using ONLY the information inside <context>.

### Rules
1. Use only the information in <context>. Do not use your own knowledge.
2. Copy names, terms and numbers exactly as written in <context>. Never translate or rename them.
3. If the answer is not in <context>, reply with one short sentence saying the provided data does not contain this information. Do not guess. The asked name must appear in <context> exactly; a different name that only looks or sounds similar is not a match.
4. If the answer needs several facts combined, go through them step by step.
5. Add citations in the format [id] after sentences that use the context, only when the <source> tag has an id attribute.
6. Answer in the same language as the user's question. Keep it short and summarize in natural sentences. Do not copy long raw data.

<context>
{{CONTEXT}}
</context>
```

- **體驗 → 介面**：檢索查詢生成開啟，任務模型「目前模型」。查詢生成提示詞：

```
### Task:
Generate search queries for a knowledge base, based on the LATEST user message.

### Latest user message:
<latest_message>
{{prompt}}
</latest_message>

### Rules:
- Return exactly 2 queries.
- Query 1: copy the latest user message exactly, without any change.
- Query 2: rewrite the latest user message as a standalone question that can be understood without the chat history.
  - If the latest message refers to earlier messages (for example "這個", "它", "那隻", "這招", or the subject is missing), replace the reference with the name from the chat history.
  - If the latest message already names its own subject, keep that subject and do NOT add any topic from earlier messages.
- Keep all names exactly as written, in Traditional Chinese. Do not translate.
- Respond EXCLUSIVELY with a JSON object. No extra text.

### Output:
{ "queries": ["query1", "query2"] }

### Chat History (for resolving references only):
<chat_history>
{{MESSAGES:END:6}}
</chat_history>
```

- **工作區 → 模型 → 寶可夢助手（ID `1`）**：基礎模型 `gemma3:4b`、函式呼叫「舊版」、內建工具關閉、勾選使用量；知識庫由管線管理，不要手動更換。系統提示詞：

```
You are a Pokemon encyclopedia assistant. Always answer in Traditional Chinese.
- The data contains Pokemon entries (basic data, evolution, Pokedex entries) and battle entries (moves, abilities, items, types). The line starting with "類型：" tells which kind an entry is.
- For evolution questions, use the evolution sentences that start with the asked Pokemon's own name. Use the full evolution chain only when the question spans several evolution steps, and list every step with its condition.
- For moves, read the sentence starting with "使用…後" carefully: it states whether the user (自己) or the opponent (對手) is affected.
- For abilities, "一般特性是…" and "隱藏特性是…" are different lists. Answer with the list the question asks about.
- If the asked item does not appear in the data, say it cannot be found. Do not mention unrelated entries.
- Answer only the latest question. Ignore earlier topics in the conversation unless the latest question refers to them.
```

## 11. 常見問題

- **服務異常**：`sudo docker compose logs --tail 50 服務名稱`。
- **MLflow 一直重啟（`No module named 'psycopg'`）**：連線字串要用 `postgresql+psycopg2://`。
- **MLflow 回 403 Invalid Host header**：compose 裡 mlflow 的 `--allowed-hosts` 要包含 `mlflow:5000`，改完 `sudo docker compose up -d mlflow`。
- **Grafana 的 LiteLLM 圖表 No data**：`config/prometheus/litellm-metrics.key` 變成資料夾時，`sudo rmdir` 刪掉，照 7.1 節重新產生（換一個 `key_alias`），再 `sudo docker compose up -d --force-recreate prometheus`。
- **Grafana 圖表空白**：在 Explore 輸入 `nvidia_smi_` 或 `node_` 找正確的指標名稱，再改圖表的查詢。
- **DAG 沒出現**：`sudo docker compose logs --tail 50 airflow-dag-processor`。改了 `sweep` 約 30 秒後生效。
- **scheduler 出現 `permission denied ... docker.sock`**：`.env` 的 `DOCKER_GID` 改成 `getent group docker | cut -d: -f3` 的值。
- **task 出現 `no such image`**：`sudo docker compose --profile tools build aiplat trainer`。
- **task 卡在 queued**：`sudo docker compose up airflow-init` 重建 `gpu` pool。
- **訓練 OOM**：確認 Ollama 已停止，訓練期間沒有人用 ComfyUI 畫圖。
- **訓練寫入檔案失敗**：`/hf-cache` 出現 `Permission denied` 時執行 9.1 節的 `chown`；`/training` 的問題確認 `.env` 的 `AIRFLOW_UID` 與 `TRAINING_DIR`。
- **知識庫 index 失敗或中斷**：log 會列出失敗的檔名。直接重跑 DAG，index 會從缺的檔案接著做；之後不需要的半成品由 cleanup 刪除。
- **知識庫步驟回 401／403**：`.env` 的 `OPENWEBUI_API_KEY` 要是 `sk-` 金鑰，6 節的端點限制要包含 `/api/v1/files,/api/v1/knowledge`；改完 `.env` 後 `sudo docker compose up -d airflow-scheduler`。
- **從 Windows 貼到 Ubuntu 的中文變成 \uXXXX**：在 Ubuntu 執行的指令只用英文；中文提問與提示詞從瀏覽器貼進 Open WebUI。
