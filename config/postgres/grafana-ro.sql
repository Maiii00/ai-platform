-- Grafana 用的唯讀帳號：只能讀用量相關的表，使用者表只開放識別欄位。
-- 要等 LiteLLM 第一次啟動建好資料表才能執行（見 README 7.1）。密碼由 psql -v pw 傳入。
\set ON_ERROR_STOP on
CREATE ROLE grafana_ro LOGIN PASSWORD :'pw';
GRANT CONNECT ON DATABASE litellm TO grafana_ro;
GRANT USAGE ON SCHEMA public TO grafana_ro;
GRANT SELECT ON "LiteLLM_SpendLogs", "LiteLLM_DailyEndUserSpend", "LiteLLM_DailyUserSpend",
  "LiteLLM_DailyTeamSpend", "LiteLLM_EndUserTable", "LiteLLM_BudgetTable", "LiteLLM_TeamTable" TO grafana_ro;
GRANT SELECT (user_id, user_email, user_alias, team_id) ON "LiteLLM_UserTable" TO grafana_ro;
