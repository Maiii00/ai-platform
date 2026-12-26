# 0002 三個應用共用一個 PostgreSQL

- 狀態：採用（2026-11-02 決定，2026-12-25 追認）

**背景**　LiteLLM、MLflow、Airflow 都需要資料庫。

**決定**　共用一個 PostgreSQL 實例，每個應用有自己的帳號與資料庫（`config/postgres/init/01-databases.sh`），彼此不能連線。映像檔選 pgvector，保留之後做向量檢索的空間。

**後果**　少維護兩個資料庫、備份只要一份。代價是三者共用連線數（`max_connections=200`）與磁碟 I/O，其中一個出問題可能影響其他兩個。
