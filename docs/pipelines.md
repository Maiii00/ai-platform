# 管線：訓練與知識庫

訓練（第 9 章）與知識庫（第 10 章）都由 Airflow 排程，實際工作在一次性容器裡執行。架構見 [architecture.md](architecture.md)。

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
| 新增訓練任務 | `training/tasks/` 加一個 yaml，資料放 `training/data/<任務>/`（這個資料夾不進 git，換機器時要自行複製、另外保存） |
| 定期重訓 | `airflow/dags/training.py` 的 `schedule=None` 改成 cron，例如 `"0 3 * * 0"` |
| 看線上是哪一版 | `sudo docker compose exec ollama ollama list`，`:latest` 和哪個 `:vN` 的 ID 相同就是哪一版 |
| 回滾 | `rollback_<任務>` 按 ▶ 填 `v2`（留空只列出版本），或 `sudo docker compose run --rm aiplat aip rollback --task <任務> --to v2` |
| 停止訓練、查失敗原因 | train task → Mark as failed；點 task 看 Logs |

### 9.3 失敗通知

任何 DAG 的 task 失敗時，會推播到 `.env` 的 `NOTIFY_URL`（ntfy 格式），沒設定就只寫進 log。用 ntfy.sh 時在手機裝 ntfy App、訂閱同一個主題即可：

```bash
echo "NOTIFY_URL=https://ntfy.sh/$(openssl rand -hex 12)" >> .env
sudo docker compose up -d
grep '^NOTIFY_URL=' .env | cut -d= -f2-
```

ntfy.sh 的主題知道名稱就能訂閱，所以用隨機字串；要完全不經過外部服務就自架 ntfy，網址換成自己的。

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

1. `sudo docker compose exec ollama ollama pull bge-m3`，再依 [install.md](install.md) 第 6 章與本文 10.3 節設定 Open WebUI。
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
