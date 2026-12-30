#!/usr/bin/env python3
"""
LiteLLM 初始設定：額度規則、Open WebUI 金鑰、Prometheus 監控金鑰。重複執行只會補上缺少的部分。

    python3 scripts/setup_litellm.py                         在 ai-platform 資料夾執行
    python3 scripts/setup_litellm.py --url http://127.0.0.1:4000

LITELLM_MASTER_KEY 從 .env（或 --env-file）讀取。只用標準函式庫，主機的 python3 就能執行。
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_METRICS_KEY_FILE = ROOT / "config" / "prometheus" / "litellm-metrics.key"

# budget_id 要和 litellm-config.yaml 的 max_end_user_budget_id 相同
BUDGET = {"budget_id": "member-default", "max_budget": 10, "budget_duration": "7d", "tpm_limit": 80000, "rpm_limit": 10}
OPENWEBUI_KEY = {"key_alias": "open-webui", "max_parallel_requests": 1000, "end_user_budget_id": BUDGET["budget_id"]}
METRICS_KEY = {"key_alias": "prometheus-metrics", "allowed_routes": ["/metrics", "/metrics/"]}


def read_env(name: str, env_file: Path) -> str:
    """從環境變數或 env_file 讀值，找不到就結束。"""
    if os.environ.get(name):
        return os.environ[name]
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip()
    raise SystemExit(f"找不到 {name}：請在 {env_file} 設定")


class LiteLLM:
    """LiteLLM 管理 API 的最小用戶端。"""

    def __init__(self, url: str, master_key: str):
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {master_key}", "Content-Type": "application/json"}

    def call(self, method: str, path: str, body: dict | None = None, **query) -> dict | list:
        """呼叫 API，回傳 JSON；HTTP 錯誤時印出回應內容並結束。"""
        url = self.url + path + (f"?{urllib.parse.urlencode(query)}" if query else "")
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, headers=self.headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as resp:
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            raise SystemExit(
                f"{method} {path} 失敗（HTTP {exc.code}）：{exc.read().decode(errors='replace')[:500]}"
            ) from None
        except urllib.error.URLError as exc:
            raise SystemExit(f"連不上 LiteLLM（{self.url}）：{exc.reason}") from None

    def find_key(self, alias: str) -> dict | None:
        """用 key_alias 找金鑰（完全相符）。"""
        resp = self.call("GET", "/key/list", key_alias=alias, return_full_object="true", size=100)
        keys = resp.get("keys", []) if isinstance(resp, dict) else []
        return next((k for k in keys if isinstance(k, dict) and k.get("key_alias") == alias), None)


def ensure_budget(api: LiteLLM) -> None:
    budgets = api.call("GET", "/budget/list") or []
    if any(b.get("budget_id") == BUDGET["budget_id"] for b in budgets):
        print(f"額度規則 {BUDGET['budget_id']}：已存在")
        return
    api.call("POST", "/budget/new", BUDGET)
    print(f"額度規則 {BUDGET['budget_id']}：已建立（每 {BUDGET['budget_duration']} {BUDGET['max_budget']} 元）")


def ensure_openwebui_key(api: LiteLLM) -> None:
    if api.find_key(OPENWEBUI_KEY["key_alias"]):
        print("Open WebUI 金鑰：已存在（金鑰只在建立時顯示一次，遺失就在 LiteLLM UI 刪掉後重跑）")
        return
    key = api.call("POST", "/key/generate", OPENWEBUI_KEY)["key"]
    print(f"Open WebUI 金鑰：已建立，貼到 Open WebUI 的連線設定（只顯示這一次）\n  {key}")


def ensure_metrics_key(api: LiteLLM, key_file: Path) -> None:
    # 空檔案是先 touch 出來、避免 Docker 把掛載點建成資料夾的，視為還沒有金鑰
    if key_file.exists() and key_file.stat().st_size > 0:
        print(f"Prometheus 金鑰：{key_file} 已存在")
        return
    if api.find_key(METRICS_KEY["key_alias"]):
        raise SystemExit("LiteLLM 已有 prometheus-metrics 金鑰，但金鑰檔不見了：在 LiteLLM UI 刪掉該金鑰後重跑")
    key = api.call("POST", "/key/generate", METRICS_KEY)["key"]
    key_file.write_text(key, encoding="utf-8")
    key_file.chmod(0o600)
    print(f"Prometheus 金鑰：已寫入 {key_file}，再交給 Prometheus 容器的帳號：")
    print(f"  sudo chown 65534:65534 {key_file} && sudo chmod 400 {key_file}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:4000", help="LiteLLM 位址")
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env", help="讀 LITELLM_MASTER_KEY 的檔案")
    parser.add_argument("--metrics-key-file", type=Path, default=DEFAULT_METRICS_KEY_FILE, help="Prometheus 金鑰檔")
    args = parser.parse_args()
    api = LiteLLM(args.url, read_env("LITELLM_MASTER_KEY", args.env_file))
    ensure_budget(api)
    ensure_openwebui_key(api)
    ensure_metrics_key(api, args.metrics_key_file)


if __name__ == "__main__":
    main()
