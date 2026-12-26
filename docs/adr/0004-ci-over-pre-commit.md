# 0004 以 CI 檢查程式碼，不用 pre-commit

- 狀態：採用（2026-12-25）

**背景**　導入 ruff、mypy、pytest 後，需要確保檢查一定會被執行。commit 可能在 Windows 或其他環境進行。

**決定**　不安裝 pre-commit，改由 GitHub Actions 在每次 push 時執行全部檢查。平常寫程式靠編輯器即時提示。

**後果**　不必在每台電腦安裝工具，任何環境 commit 都會被同一套規則檢查。代價是要 push 之後才知道結果。
