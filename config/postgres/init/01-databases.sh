#!/bin/bash
# 建立三個 app 各自的 role 與 database。
set -euo pipefail

create() {
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres \
       -v app="$1" -v pw="$2" <<'SQL'
CREATE ROLE :"app" LOGIN PASSWORD :'pw';
CREATE DATABASE :"app" OWNER :"app";
REVOKE CONNECT ON DATABASE :"app" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"app" TO :"app";
SQL
}

create litellm "$LITELLM_DB_PASSWORD"
create mlflow  "$MLFLOW_DB_PASSWORD"
create airflow "$AIRFLOW_DB_PASSWORD"
