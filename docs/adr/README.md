# 架構決策紀錄（ADR）

0001～0005 是分支之前（主機 A）做的決定；0006 之後的決定才和 Spark 有關。

每份記錄一個決定：當時的背景、決定了什麼、帶來什麼後果。決定改變時新增一份並把舊的標成「已取代」，不修改舊紀錄。

| 編號 | 決定 | 狀態 |
| --- | --- | --- |
| [0001](0001-single-host-compose.md) | 單機 Docker Compose，不用 Kubernetes | 採用（由 0006 補充） |
| [0002](0002-single-postgres.md) | 三個應用共用一個 PostgreSQL | 採用 |
| [0003](0003-ephemeral-job-containers.md) | 管線工作以一次性容器執行 | 採用 |
| [0004](0004-ci-over-pre-commit.md) | 以 CI 檢查程式碼，不用 pre-commit | 採用 |
| [0005](0005-dag-common-and-env.md) | DAG 共用模組、部署名稱由環境變數傳入 | 採用 |
| [0006](0006-branch-per-host.md) | 每台機器一個分支，兩邊完全獨立 | 採用 |
| [0007](0007-no-backup-until-offsite.md) | 有異地儲存之前不做自動備份 | 採用 |
| [0008](0008-read-only-mcp-first.md) | 維運工具先以唯讀 MCP 提供 | 採用 |
| [0009](0009-rtx-spark-windows-native-inference.md) | RTX Spark：推論在 Windows 原生執行，其他服務放 WSL2 的 Docker | 採用 |
