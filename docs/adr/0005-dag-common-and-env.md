# 0005 DAG 共用模組、部署名稱由環境變數傳入

- 狀態：採用（2026-12-25）

**背景**　`training.py` 與 `rag.py` 各自複製了建立 DockerOperator、失敗通知等程式，並把容器、網路名稱寫死；compose 專案名稱一改 DAG 就壞。

**決定**　共用程式放在 `airflow/dags/dag_common/`（以 `.airflowignore` 排除掃描，取不易撞名的名稱，因為 Airflow 把 DAG 資料夾加在 `sys.path` 最後）。部署名稱由 compose 的 `x-airflow` 以 `AIP_*` 環境變數傳入，預設值供本機測試。

**後果**　新增 DAG 只要描述結構；部署相關的名稱都在 compose 一處。重構以 Airflow 3.3.2 解析前後的 DAG 逐項比對驗證。
