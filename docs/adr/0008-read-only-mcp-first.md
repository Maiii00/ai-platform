# 0008 維運工具先以唯讀 MCP 提供，會改動系統的工具留到資安階段

- 狀態：採用（2026-12-26）

**背景**　希望在 Open WebUI 裡直接問模型「上次評估通過率多少」「排程有沒有失敗」「這週用了多少 token」，不用分別開 MLflow、Airflow、Grafana。Open WebUI 0.11.4 原生支援 MCP（Streamable HTTP），不需要另外架 mcpo 之類的轉接服務。工具一旦能觸發 DAG、改設定或停服務，模型的一次誤判（或對話內容裡的提示注入）就會直接動到系統，而目前還沒做資安（存取控制、審核紀錄、確認流程）。

**決定**　新增 `ops-mcp` 服務（`services/ops-mcp/`，官方 `mcp` Python SDK），第一版只提供查詢：

| 工具 | 資料來源 | 存取方式 |
| --- | --- | --- |
| `list_eval_runs`、`get_eval_run` | MLflow REST API | 只呼叫查詢 API |
| `list_dag_runs`、`get_dag_run_tasks` | Airflow REST API | Airflow 的 viewer 帳號 `ops-mcp`，伺服器端就不允許寫入 |
| `llm_usage`、`service_health` | Prometheus | 只用查詢 API，不需要任何金鑰 |

LiteLLM 用量刻意從 Prometheus 讀，而不是呼叫 LiteLLM 的管理 API，避免把 master key 交給 MCP 服務。所有工具都標記 `readOnlyHint`。服務不開 port，只接受 Host 為 `ops-mcp:8000`（以及容器內本機）的請求。Open WebUI 端沒有設定 `access_grants`，所以只有管理員看得到這組工具。

**後果**
- 管理員可以用對話查詢平台狀態；查詢本身不會改變任何東西，模型誤用的代價是錯誤回答，不是錯誤操作。
- 觸發 DAG、暫停推論服務這類操作仍要到 Airflow 或命令列手動做。資安階段再加入寫入工具，屆時需要：獨立的密碼檔（目前 `ops-mcp` 和 `admin` 的密碼在同一個 `passwords.json`）、Open WebUI 的工具確認流程、操作紀錄。
- MCP 服務和 Open WebUI 之間沒有驗證，靠的是它只在 compose 內部網路提供；同一個網路上的其他容器也能呼叫，資安階段一起處理。
