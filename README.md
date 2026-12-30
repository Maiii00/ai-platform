# AI 平台（RTX Spark）

> 這個分支是 RTX Spark 的安裝。每台機器一個分支：主機 A 見 `master` 分支（[ADR 0006](docs/adr/0006-branch-per-host.md)）。

在 RTX Spark（GB10、128GB 統一記憶體、Windows 11 on ARM）上跑大模型：Windows 端的 llama-server 負責推論，WSL2 的 Docker 裡，LiteLLM 負責計費與限流，Open WebUI 是使用者介面，MLflow 記錄對話追蹤與模型評估，Airflow 每週排程評估並在退步時通知，Prometheus 與 Grafana 負責監控；管理員可以在 Open WebUI 透過唯讀的 MCP 工具，用對話查詢這些資訊。

| 元件 | 版本 |
| --- | --- |
| llama.cpp | b12948（Windows ARM64、CUDA 13.5，Windows 原生執行） |
| 模型 | Qwen3.8-Flash-Next UD-IQ4_XS + MTP（NVIDIA 官方 RTX Spark recipe，`config/llama-cpp/`） |
| LiteLLM | v1.103.1 |
| Open WebUI | 0.11.4 |
| PostgreSQL | 16（pgvector 0.8.7） |
| MLflow | v3.17.1 |
| Airflow | 3.3.2 |
| Prometheus／Grafana | v3.15.0／13.2.4 |
| MCP Python SDK | 2.3.0（`services/ops-mcp/`） |

## 文件

| 文件 | 內容 |
| --- | --- |
| [docs/install.md](docs/install.md) | 安裝、設定、換模型、手動匯出與還原、驗證清單 |
| [docs/architecture.md](docs/architecture.md) | 架構、記憶體分配、規劃中的階段 |
| [docs/adr/](docs/adr/) | 架構決策紀錄 |
| [CHANGELOG.md](CHANGELOG.md) | 版本紀錄（tag：`spark-v<版本>`） |
