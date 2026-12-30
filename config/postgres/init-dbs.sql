-- 建立 MLflow 與 Airflow 的帳號與資料庫。由 db-init 服務在每次啟動時執行，可重複執行；
-- 密碼一律以 .env 為準（psql -v mlflow_pw、-v airflow_pw 傳入）。
\set ON_ERROR_STOP on

SELECT format('CREATE ROLE mlflow LOGIN PASSWORD %L', :'mlflow_pw')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mlflow') \gexec
ALTER ROLE mlflow PASSWORD :'mlflow_pw';
SELECT 'CREATE DATABASE mlflow OWNER mlflow'
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'mlflow') \gexec
REVOKE CONNECT ON DATABASE mlflow FROM PUBLIC;
GRANT CONNECT ON DATABASE mlflow TO mlflow;

SELECT format('CREATE ROLE airflow LOGIN PASSWORD %L', :'airflow_pw')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'airflow') \gexec
ALTER ROLE airflow PASSWORD :'airflow_pw';
SELECT 'CREATE DATABASE airflow OWNER airflow'
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow') \gexec
REVOKE CONNECT ON DATABASE airflow FROM PUBLIC;
GRANT CONNECT ON DATABASE airflow TO airflow;
