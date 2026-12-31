# RTX Spark 安裝

> **狀態：尚未在實機驗證。** compose 與腳本已通過語法與邏輯檢查，第一次部署請照最後的「驗證清單」逐項確認。

在 RTX Spark（GB10、128GB 統一記憶體、Windows 11 on ARM）上架好大模型服務。分成兩邊（[ADR 0009](adr/0009-rtx-spark-windows-native-inference.md)）：

| 位置 | 跑什麼 | 原因 |
| --- | --- | --- |
| Windows | llama-server（推論，用 GPU） | NVIDIA 給 RTX Spark 的官方 recipe 都是 Windows 原生的 llama.cpp |
| WSL2 + Docker Desktop | LiteLLM、Open WebUI、PostgreSQL、MLflow、Airflow、Prometheus、Grafana、ops-mcp | 都不需要 GPU，沿用 Linux 的 compose |

標 PowerShell 的指令在 Windows 執行，標 bash 的在 WSL 的 `~/ai-platform` 執行。

## 1. Windows 與 WSL2

確認驅動程式（PowerShell）：

```powershell
nvidia-smi
```

成功：印出 GPU 資訊。官方 recipe 驗證時的驅動是 620.91，版本差很多時先更新。

不讓電腦睡眠（PowerShell，系統管理員）：

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

- `powercfg /change`：修改目前電源計畫的設定。`standby-timeout-ac`、`hibernate-timeout-ac` 是插電時進入睡眠、休眠前的分鐘數，`0` 代表永不。睡眠時推論服務和所有容器都會停止。

安裝 WSL2 與 Ubuntu（PowerShell，系統管理員，裝完重新開機）：

```powershell
wsl --install -d Ubuntu-24.04
```

- `wsl --install`：啟用 WSL2 需要的 Windows 功能並安裝 Linux 發行版；`-d Ubuntu-24.04` 指定要裝的發行版。第一次開啟 Ubuntu 時會要你建立 Linux 帳號。

限制 WSL2 的記憶體：建立 `C:\Users\<你的帳號>\.wslconfig`，內容：

```ini
[wsl2]
memory=24GB
```

WSL2 預設最多可以用一半的記憶體（64GB），而 llama-server 載入 Flash-Next 要約 78GB 以上，兩邊加起來會超過 128GB。所有容器實際用量約 10～16GB，24GB 足夠。改完執行 `wsl --shutdown`（關閉所有 WSL 執行個體，下次開啟時套用新設定）。

安裝 Docker Desktop（Windows ARM64 版），在 Settings → Resources → WSL integration 開啟 Ubuntu-24.04。確認（bash）：

```bash
docker version
docker run --rm hello-world
```

- `docker version`：顯示客戶端與伺服器（Docker Desktop）的版本；兩段都有才代表 WSL 連得到 Docker。
- `docker run --rm hello-world`：執行測試容器，`--rm` 結束後自動刪除容器。

在 WSL 裡取得這個 repo（放在 WSL 的檔案系統，不要放在 `/mnt/c`：bind mount 比較快，換行與權限也和 Linux 相同）：

```bash
git clone -b spark https://github.com/Maiii00/ai-platform.git ~/ai-platform
cd ~/ai-platform
```

（選用）確認 WSL 裡能不能用 GPU，之後的訓練、圖片生成需要：

```bash
nvidia-smi
```

結果記到驗證清單；不影響目前的服務。

## 2. 推論服務（llama-server）

預設採用 NVIDIA 官方為 RTX Spark 128GB 驗證過的組合（[Local AI Inference Recipes](https://github.com/NVIDIA/local-ai-inference-recipes)，2026-12-03）：

| 項目 | 內容 |
| --- | --- |
| 模型 | `unsloth/Qwen3.8-Flash-Next-GGUF` 的 UD-IQ4_XS（125B MoE，每個 token 啟用 6B；可看圖、支援工具呼叫；Qwen Community License） |
| 加速 | MTP speculative decoding（`ggml-org/Qwen3.8-Flash-Next-GGUF` 的 Q8_0 MTP head） |
| 引擎 | llama.cpp b12948，Windows ARM64 CUDA 13.5 |
| 官方實測 | 單一請求輸出約 47 token/s、讀取 prompt 約 610 token/s；上下文 262K；一次處理一個請求 |

下載 llama.cpp（PowerShell）：

```powershell
New-Item -ItemType Directory -Force C:\ai-llm\llama | Out-Null
cd C:\ai-llm
$base = "https://github.com/ggml-org/llama.cpp/releases/download/b12948"
Invoke-WebRequest "$base/llama-b12948-bin-win-cuda-13.5-arm64.zip" -OutFile llama.zip
Invoke-WebRequest "$base/cudart-llama-bin-win-cuda-13.5-arm64.zip" -OutFile cudart.zip
(Get-FileHash llama.zip).Hash
(Get-FileHash cudart.zip).Hash
Expand-Archive llama.zip -DestinationPath llama -Force
Expand-Archive cudart.zip -DestinationPath llama -Force
```

- `New-Item -ItemType Directory -Force`：建立資料夾，已存在也不報錯；`| Out-Null` 不顯示輸出。
- `Invoke-WebRequest ... -OutFile`：下載檔案。兩個 zip 分別是 llama.cpp 本體和它需要的 CUDA 執行階段。
- `Get-FileHash`：計算 SHA256。要分別等於 GitHub release 公布的 `E48F3CE34D952BD777C61A563341696BB6D9181FA3D136519BD1CAF68AA08247` 與 `F89E7B2457F627D052DD99F42205DDFD01964454809754CDC649CFFC74320DCA`，不同就不要使用。
- `Expand-Archive -DestinationPath llama -Force`：解壓縮到 `llama` 資料夾，`-Force` 覆蓋同名檔案。完成後 `C:\ai-llm\llama\llama-server.exe` 要存在，多一層資料夾時把內容移上來。

把啟動腳本和 recipe 複製到 Windows（bash）：

```bash
cp windows/*.ps1 config/llama-cpp/*.ps1 /mnt/c/ai-llm/
```

- `/mnt/c` 是 WSL 看到的 C 槽。腳本或 recipe 有更新時要重新複製。

第一次在前景啟動（PowerShell），會下載約 80GB 的權重到 `%USERPROFILE%\.cache\huggingface\hub`，C 槽要留 90GB 以上：

```powershell
powershell -ExecutionPolicy Bypass -File C:\ai-llm\start-llm.ps1 -Recipe qwen3.8-flash-next
```

- `-ExecutionPolicy Bypass`：只對這次執行略過腳本執行原則（Windows 預設不允許執行本機以外來源的腳本），不會改系統設定。
- `-File`：要執行的腳本；`-Recipe`：使用 `C:\ai-llm\` 底下哪一份 recipe。

出現找不到 `MSVCP140.dll` 或 `VCRUNTIME140.dll` 時，安裝 Microsoft Visual C++ 可轉散發套件的 ARM64 版再試。

模型參數在 `config/llama-cpp/qwen3.8-flash-next.ps1`，和官方 recipe 逐字相同；`start-llm.ps1` 只多加 `--alias qwen3.8-flash-next`（LiteLLM 用的名稱）、`--metrics`（給 Prometheus）與 `--log-file`（`C:\ai-llm\logs\`）。llama-server 只在 `127.0.0.1:9931` 提供服務，區網連不到；容器經由 Docker Desktop 的 `host.docker.internal` 連線。看到 `server is listening` 後按 Ctrl+C 停止，改成登入時自動啟動（PowerShell）：

```powershell
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
  -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\ai-llm\start-llm.ps1 -Recipe qwen3.8-flash-next"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "ai-llm" -Action $action -Trigger $trigger -Settings $settings
Start-ScheduledTask -TaskName "ai-llm"
```

- `New-ScheduledTaskAction`：排程要執行的程式與參數；`-NoProfile` 不載入個人設定，`-WindowStyle Hidden` 不顯示視窗。
- `New-ScheduledTaskTrigger -AtLogOn -User`：這個帳號登入時觸發。Docker Desktop 也是登入後才啟動，所以這台要保持登入（或設定自動登入）。
- `New-ScheduledTaskSettingsSet`：`-ExecutionTimeLimit ([TimeSpan]::Zero)` 取消預設 3 天的執行時間上限；`-RestartCount 3 -RestartInterval` 失敗時每隔 1 分鐘重試，最多 3 次。
- `Register-ScheduledTask`：以名稱 `ai-llm` 註冊；`Start-ScheduledTask`：現在就執行一次。

如果第 4 步的 `check_llm.py` 顯示連不到（容器碰不到只聽 `127.0.0.1` 的服務），改成聽所有介面：註冊排程時在參數最後加上 `-ListenHost 0.0.0.0`。Windows 防火牆詢問是否允許 llama-server 時選「取消」，讓區網連不進來；同一台電腦上的 Docker Desktop 不受防火牆影響。

停止推論服務（例如要把記憶體讓給其他工作）：`Stop-ScheduledTask ai-llm` 結束排程，再用 `Stop-Process -Name llama-server` 結束 llama-server 本身（排程結束時不一定會一併結束它）。

## 3. 密碼與設定

在 WSL 執行（bash）：

```bash
(set -C; cat > .env) <<EOF
WEBUI_SECRET_KEY=$(openssl rand -hex 32)
LITELLM_MASTER_KEY=sk-$(openssl rand -hex 32)
LITELLM_SALT_KEY=sk-$(openssl rand -hex 32)
LITELLM_DB_PASSWORD=$(openssl rand -hex 32)
MLFLOW_DB_PASSWORD=$(openssl rand -hex 32)
AIRFLOW_DB_PASSWORD=$(openssl rand -hex 32)
AIRFLOW_JWT_SECRET=$(openssl rand -hex 32)
AIRFLOW_FERNET_KEY=$(openssl rand -base64 32)
AIRFLOW_UID=$(id -u)
DOCKER_GID=$(stat -c %g /var/run/docker.sock)
GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 16)
GRAFANA_DB_PASSWORD=$(openssl rand -hex 32)
LLM_RECIPE=qwen3.8-flash-next
LLM_SERVED_NAME=qwen3.8-flash-next
EOF
chmod 600 .env
touch config/prometheus/litellm-metrics.key
```

- `set -C`：`.env` 已存在時不覆蓋，避免重跑時換掉密碼。
- `stat -c %g /var/run/docker.sock`：Docker socket 所屬群組的編號，Airflow 啟動評估容器時需要。

每個變數的用途見 `.env.example`。`.env` 要另外備份，`LITELLM_SALT_KEY` 之後不能改。`touch` 先建立空的金鑰檔，避免 Docker 把掛載點建成資料夾（第 5 步會寫入）。

## 4. 啟動

```bash
docker compose pull --ignore-buildable
docker compose build
docker compose run --rm --no-deps --entrypoint python eval /work/scripts/check_llm.py
```

- `pull --ignore-buildable`：下載現成的映像檔，略過要自己建置的；會確認每個映像檔都有 arm64 版本，有缺的會直接報錯。
- `build`：在官方映像檔上加裝 MLflow 需要的套件，建置 ops-mcp 與評估映像檔（評估腳本和題庫打包在裡面）。
- `run --rm --no-deps --entrypoint python eval ...`：用評估容器跑一次 `scripts/check_llm.py`，`--no-deps` 不連帶啟動其他服務，`--entrypoint` 換成直接執行 Python。

成功：先顯示 `/health` 回應 200，再顯示 `get_weather` 的工具呼叫與 `[通過] 工具呼叫正常`。這一步同時確認容器連得到 Windows 端的 llama-server。再啟動所有服務：

```bash
docker compose up -d
docker compose ps
```

成功：所有服務都是 `running`，有健康檢查的是 `healthy`。

| 入口 | 網址 | 登入 |
| --- | --- | --- |
| Open WebUI | `http://Spark的IP:8080` | 第 6 步建立的管理員 |
| LiteLLM | `http://Spark的IP:4000/ui` | `admin`／`.env` 的 `LITELLM_MASTER_KEY` |
| Grafana | `http://Spark的IP:3000` | `admin`／`.env` 的 `GRAFANA_ADMIN_PASSWORD` |
| MLflow | `http://127.0.0.1:5000` | 無（只限這台電腦） |
| Airflow | `http://127.0.0.1:8081` | `admin`／第 11 步的密碼（只限這台電腦） |

Docker Desktop 把對外的 port 開在 Windows 上，第一次從別台連線時 Windows 防火牆可能會詢問，只允許「私人網路」。

## 5. LiteLLM

```bash
python3 scripts/setup_litellm.py
sudo chown 65534:65534 config/prometheus/litellm-metrics.key
sudo chmod 400 config/prometheus/litellm-metrics.key
docker compose restart prometheus
```

腳本會建立三樣東西，重跑只會補上缺少的部分：

- 額度規則 `member-default`（與 `config/litellm/litellm-config.yaml` 的 `max_end_user_budget_id` 相同）：每 7 天 10 元、TPM 80000、RPM 10。
- Open WebUI 用的金鑰：只顯示這一次，第 6 步要用。
- Prometheus 監控金鑰：寫進 `config/prometheus/litellm-metrics.key`。

在 `http://Spark的IP:4000/ui` 設定：

- **團隊**：Teams → Create New Team（名稱自訂），Member Permissions 勾選 `/key/generate`。
- **API 使用者**：Internal Users → Invite User，email 與 Open WebUI 相同，Team 選上面的團隊；邀請連結的 `127.0.0.1` 換成 Spark 的 IP 再傳給對方，對方登入後自行在 Virtual Keys 建立金鑰。

## 6. Open WebUI

開 `http://Spark的IP:8080` 註冊第一個帳號，它會成為管理員。在「設定 → 管理員」，每頁改完按「儲存」：

- **系統 → 驗證**：新註冊使用者關閉；API 金鑰開啟；端點限制開啟，填 `/api/chat/completions,/api/v1/chat/completions,/api/models,/api/v1/models`。
- **AI → 連線**：Ollama API 關閉。OpenAI API 只留一條：URL `http://litellm:4000/v1`、驗證 Bearer 填第 5 步的 Open WebUI 金鑰、API 類型「對話續寫」、供應商保持預設，其他欄位留空。直接連線、快取基礎模型清單關閉。
- **AI → 模型**：設為公開、函式呼叫選「原生」（大模型能正確處理工具呼叫）、勾選能力「使用量」與「視覺」（Qwen3.8 看得懂圖片）。關閉 Arena Model。
- **介面**：自動產生標題、標籤、追問建議都會各送一次請求給同一個模型，而 llama-server 一次只處理一個請求，建議關閉，避免使用者的提問排在後面。
- **工具 → 網路搜尋**（選用）：開啟，並開啟搜尋確認；引擎 DDGS；結果數量 3。
- **建立使用者**：管理員控制台 → 使用者 → 新增，角色「使用者」，email 全小寫。要用 API 的人，email 要和 LiteLLM 邀請的相同。

## 7. 監控

Grafana 唯讀帳號（這台的資料庫管理帳號是 `litellm`）：

```bash
PW=$(grep '^GRAFANA_DB_PASSWORD=' .env | cut -d= -f2)
docker compose exec -T postgres psql -U litellm -d litellm -v pw="$PW" < config/postgres/grafana-ro.sql
unset PW
```

成功：依序顯示 `CREATE ROLE` 和四行 `GRANT`。儀表板自動載入到「AI 平台」資料夾，「llama-server 推論」顯示處理中與排隊的請求、輸出速度與 MTP 接受率。

主機的 CPU、記憶體、GPU 目前沒有收集：容器跑在 WSL2 的虛擬機裡，看不到 Windows 本身。先用工作管理員看；需要長期紀錄時再在 Windows 裝 windows_exporter。

## 8. 換模型

每個模型一份 recipe，放在 `config/llama-cpp/`：

1. 到 [Local AI Inference Recipes](https://github.com/NVIDIA/local-ai-inference-recipes) 找 `models/<模型>/rtx-spark/windows/llama-cpp/` 底下的 `recipe.yaml`，照 `qwen3.8-flash-next.ps1` 的格式把 `serve.command` 的參數逐字寫成 `$RecipeArgs`，`$RecipeBuild` 填 recipe 的 `backend_version`（不同版本時要另外下載那一版的 llama.cpp）。
2. `.env` 的 `LLM_RECIPE`、`LLM_SERVED_NAME` 改成新名稱；`config/litellm/litellm-config.yaml` 的兩個名稱改成同一個新名稱。
3. 重新複製到 `C:\ai-llm\`（第 2 步的 `cp`），重新註冊排程時把 `-Recipe` 改成新名稱（`Unregister-ScheduledTask ai-llm` 刪除舊的）。
4. `docker compose up -d litellm`，再跑第 4 步的 `check_llm.py`（`--model` 指定新名稱）。

- 官方也有 Qwen3.8-27B 的 RTX Spark recipe（Q4_K_M + DFlash，約 36GB），需要把記憶體留給其他工作時可以換成它。
- 不要自行調高 `--ctx-size` 或 `--parallel`：官方 recipe 的值是在 128GB 上實測過的。

## 9. 備份

目前不做自動備份：備份檔和原始資料在同一顆硬碟，硬碟故障時會一起遺失（[ADR 0007](adr/0007-no-backup-until-offsite.md)）。需要搬資料時（換機器、存到外接硬碟），手動匯出 LiteLLM 與 MLflow 的資料庫：

```bash
docker compose exec -T postgres pg_dumpall -U litellm | gzip > spark-pg-$(date +%F).sql.gz
```

還原到全新的 volume：

```bash
docker compose up -d postgres
gunzip -c spark-pg-<日期>.sql.gz | docker compose exec -T postgres psql -U litellm -d postgres
docker compose up -d
```

匯出檔裡的帳號密碼是匯出當時的值，`.env` 要一起保存。Open WebUI 的對話在 volume `open-webui-data`，模型權重可重新下載。

## 10. 追蹤與評估（MLflow）

**追蹤**：LiteLLM 把每一次對話記成 MLflow trace（`config/litellm/litellm-config.yaml` 的 `callbacks`），在 MLflow 的 Traces 頁籤可以看到每次請求的 prompt、回應、token 數與延遲。內容只存在這台電腦的 MLflow；不想記錄時，把 `callbacks` 裡的 `"mlflow"` 拿掉再 `docker compose up -d litellm`。

**評估**：用 `eval/questions.jsonl` 的題目問模型，依規則評分（關鍵字、JSON 格式、行數、工具呼叫是否正確），結果記到 MLflow 的「model-eval」實驗：

```bash
docker compose run --rm eval
docker compose run --rm eval --only 8,9,10           # 只跑工具呼叫的題目
docker compose run --rm eval --min-pass-rate 0.8     # 低於門檻以結束碼 1 結束
```

換模型前後各跑一次，在 MLflow 比較兩個 run 的通過率與速度。新增題目的格式見 `scripts/eval_models.py` 開頭；題目要能用規則判斷對錯。題庫和評估腳本打包在評估映像檔裡（`config/eval/Dockerfile`），手動評估和 Airflow 排程用的是同一份；改了 `eval/` 或 `scripts/eval_models.py` 後要執行 `docker compose build eval`。

## 11. 排程評估（Airflow）

DAG `model_eval` 每週一 03:00 跑一次第 10 步的評估，通過率低於門檻（預設 0.8）就判定失敗；有設定 `NOTIFY_URL` 時推播到手機。換模型後可以手動觸發，在觸發畫面調整門檻。

```bash
docker compose exec airflow-apiserver cat /opt/airflow/auth/passwords.json
```

顯示 `admin` 的密碼。登入後打開 `model_eval` 的開關（新 DAG 預設暫停）。

失敗通知（ntfy 格式，選用）：

```bash
echo "NOTIFY_URL=https://ntfy.sh/$(openssl rand -hex 12)" >> .env
docker compose up -d
grep '^NOTIFY_URL=' .env | cut -d= -f2-
```

在手機裝 ntfy App、訂閱同一個主題。ntfy.sh 的主題知道名稱就能訂閱，所以用隨機字串；要完全不經過外部服務就自架 ntfy。

## 12. 維運工具（MCP）

`ops-mcp` 是唯讀的 MCP 伺服器，讓模型查詢評估結果、Airflow 執行狀態、用量與健康狀態（[ADR 0008](adr/0008-read-only-mcp-first.md)）。它用 Airflow 的 viewer 帳號 `ops-mcp`，這個帳號的密碼在 api-server 啟動時自動產生；從舊版升級時要重啟 api-server 才會產生：

```bash
docker compose up -d --build airflow-apiserver ops-mcp
docker compose exec airflow-apiserver cat /opt/airflow/auth/passwords.json
```

- `up -d`：在背景啟動（或依設定變更重建）指定的服務；`--build`：先依 Dockerfile 建置映像檔。
- 第二行確認檔案裡同時有 `admin` 和 `ops-mcp`。

Open WebUI 第一次啟動時會從 compose 的 `TOOL_SERVER_CONNECTIONS` 寫入這組工具；如果 Open WebUI 在加入這項設定之前就啟動過，要到管理員設定的工具伺服器連線手動新增：類型 MCP、URL `http://ops-mcp:8000/mcp`、驗證「無」。

使用方式：對話時在輸入框的工具選單勾選「平台維運（唯讀）」，再問例如「最近一次評估的通過率？哪幾題沒過？」「model_eval 最近有失敗嗎？」「過去 24 小時用了多少 token？」。這組工具沒有開放給一般使用者。

## 13. 圖片與影片（ComfyUI）

ComfyUI 照 NVIDIA 的 RTX Spark 指南裝在 Windows 上（Comfy Desktop，[Set Up RTX Spark as Your Always-On AI Hub](https://github.com/NVIDIA/dgx-spark-playbooks/tree/main/nvidia/playbook-ai-hub) 的 Creators 分頁），不放進 compose。

Flash-Next 約占 78GB，和影片模型放不進同一個 128GB，所以用 `switch-mode.ps1` 切換（第 2 步已經複製到 `C:\ai-llm\`）。PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File C:\ai-llm\switch-mode.ps1 media
powershell -ExecutionPolicy Bypass -File C:\ai-llm\switch-mode.ps1 llm
```

- `media`：停止排程 `ai-llm` 並結束 llama-server，顯示可用記憶體。之後在 ComfyUI 生成。
- `llm`：先呼叫 ComfyUI 的 `/free` 卸載模型，再啟動排程 `ai-llm`，等 llama-server 載入完成（約幾分鐘）才結束。
- ComfyUI 不是開在 `http://127.0.0.1:8188` 時，加上 `-ComfyUrl http://127.0.0.1:<port>`。

`media` 模式期間 Open WebUI 的對話、LiteLLM 的 API 與 Airflow 的排程評估都會失敗（排程評估在每週一 03:00，失敗會推播）；用完記得切回 `llm`。

Wan 2.2 的約略用量（ComfyUI 重新打包的檔案，實際以你下載的檔案為準）：

| 模型 | 精度 | 擴散模型 | 文字編碼器（umt5-xxl） |
| --- | --- | --- | --- |
| T2V／I2V A14B（高雜訊、低雜訊兩個專家，輪流載入） | fp16 | 每個約 28GB | 約 11GB（fp8 約 6.7GB） |
| T2V／I2V A14B | fp8 | 每個約 14GB | 同上 |
| TI2V 5B | fp16 | 約 10GB | 同上 |

`media` 模式下 ComfyUI 大約有 90GB 可用，fp16 的 A14B 也放得下。

ComfyUI 沒有登入功能，連得到的人都能用：只在這台電腦使用時不要加 `--listen`；要從別台電腦用時，只在私人網路或 Tailscale 開放，不要在路由器轉送 port。

## 驗證清單

第一次部署時逐項確認。標 ★ 的是 RTX Spark 特有、目前只有推論沒有實測依據的項目：

**Windows 與推論**
- [ ] `nvidia-smi` 的驅動版本（官方驗證 620.91）
- [ ] ★ llama-server 啟動完成，下載的權重約 80GB；工作管理員看到的記憶體用量記下來（判斷 `.wslconfig` 的 24GB 是否合適）
- [ ] ★ `check_llm.py` 通過：容器經由 `host.docker.internal` 連得到只聽 `127.0.0.1` 的 llama-server
- [ ] 登入後排程 `ai-llm` 自動啟動 llama-server；`Stop-ScheduledTask` 加 `Stop-Process` 能完全停止
- [ ] ★ WSL 裡的 `nvidia-smi` 結果（決定訓練、圖片生成能不能在 WSL 跑）

**容器**
- [ ] `docker compose pull` 全部成功（2026-12-25 已查證所有映像檔都有 arm64 版本）
- [ ] `docker compose build` 成功（LiteLLM 加裝 mlflow-skinny、MLflow 加裝 psycopg2、ops-mcp）
- [ ] ★ `chown 65534` 之後 Prometheus 讀得到 `litellm-metrics.key`（WSL 的檔案權限經 Docker Desktop 掛載後仍有效）
- [ ] `setup_litellm.py` 三項都建立成功
- [ ] Open WebUI 能和 `qwen3.8-flash-next` 對話、能看圖；回應速度記下來，和官方的約 47 token/s 比較
- [ ] Open WebUI 的工具（例如網路搜尋）能被模型正確呼叫
- [ ] Grafana 的 LiteLLM、llama-server 儀表板有資料；Prometheus 的 `llama-cpp`、`litellm` 目標都是 `1`
- [ ] `docker compose logs db-init` 顯示建立 mlflow 帳號與資料庫；MLflow 的 `/health` 回 OK
- [ ] 在 Open WebUI 對話後，MLflow 的 Traces 出現這筆紀錄
- [ ] `docker compose run --rm eval` 跑完，MLflow 的 model-eval 出現 run，記下通過率
- [ ] ★ Airflow 四個服務都是 healthy；手動觸發 `model_eval` 成功（scheduler 透過 Docker Desktop 的 docker.sock 啟動評估容器；出現 `permission denied ... docker.sock` 時，在 WSL 執行 `docker run --rm -v /var/run/docker.sock:/s alpine ls -ln /s`（`-v` 把 socket 掛進暫時的容器，`ls -ln` 以數字顯示擁有者與群組），把顯示的群組編號填進 `.env` 的 `DOCKER_GID`），MLflow 多一個 run
- [ ] 把門檻設成 1.0 手動觸發一次，確認任務失敗、手機收到通知（有設定 `NOTIFY_URL` 時）
- [ ] `ops-mcp` 是 healthy；Open WebUI 的工具選單出現「平台維運（唯讀）」，問「最近一次評估的通過率」能回答出和 MLflow 相同的數字
- [ ] 問「model_eval 最近的執行狀態」能列出 Airflow 的紀錄；問「服務健康狀態」時 `llama-cpp`、`litellm` 都是 true

**圖片與影片**
- [ ] ★ `switch-mode.ps1 media` 之後可用記憶體增加約 80GB；ComfyUI 能跑 Wan 2.2 的工作流程，記下 fp16／fp8 的生成時間
- [ ] ★ `switch-mode.ps1 llm` 會讓 ComfyUI 卸載模型（確認 ComfyUI 的 port），llama-server 恢復後 `check_llm.py` 通過
