# 0003 管線工作以一次性容器執行

- 狀態：採用（2026-11-02 決定，2026-12-25 追認）

**背景**　訓練要 GPU 與大量套件（torch、unsloth），知識庫建置要連 Open WebUI；Airflow 本身的映像檔不該裝這些。

**決定**　Airflow 只負責排程，每個 task 用 DockerOperator 起一次性容器執行 `aip` 子指令（`ai-platform-aiplat`、`ai-platform-trainer` 兩個映像檔）。成功就刪除容器，失敗保留現場。

**後果**　Airflow 與工作環境的套件互不干擾，工作容器可以單獨用 `docker compose run` 重現。代價是 scheduler 要掛 `docker.sock`，等同主機 root 權限（列在資安待辦）。
