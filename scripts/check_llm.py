"""確認 Windows 端的 llama-server 能從容器連到，且工具呼叫正常（docs/install.md 第 4 步）。

    docker compose run --rm --no-deps --entrypoint python eval /work/scripts/check_llm.py

只用標準函式庫，任何有 Python 的容器都能跑。成功時結束碼為 0。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

TOOL = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get current weather for a location.",
        "parameters": {"type": "object", "properties": {"location": {"type": "string"}}, "required": ["location"]},
    },
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("LLM_URL", "http://host.docker.internal:9931"))
    parser.add_argument("--model", default=os.environ.get("EVAL_MODEL", "qwen3.8-flash-next"))
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    try:
        with urllib.request.urlopen(f"{args.url}/health", timeout=10) as resp:
            print(f"[通過] {args.url}/health 回應 {resp.status}")
    except urllib.error.HTTPError as exc:
        sys.exit(f"[失敗] /health 回應 {exc.code}（503 代表模型還在載入）")
    except OSError as exc:
        sys.exit(f"[失敗] 連不到 {args.url}：{exc}。確認 Windows 端 llama-server 已啟動（docs/install.md 第 2 步）")

    body = {
        "model": args.model,
        "messages": [{"role": "user", "content": "Use get_weather to look up the weather in Taipei."}],
        "tools": [TOOL],
        "tool_choice": "auto",
        "max_tokens": 4096,
    }
    request = urllib.request.Request(
        f"{args.url}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=args.timeout) as resp:
        data = json.load(resp)
    seconds = time.monotonic() - started

    choice = data["choices"][0]
    calls = choice["message"].get("tool_calls") or []
    tokens = (data.get("usage") or {}).get("completion_tokens") or 0
    print(f"finish_reason={choice.get('finish_reason')}，{tokens} token，{seconds:.1f}s")
    for call in calls:
        print(f"  tool_call：{call['function']['name']}({call['function']['arguments']})")
    ok = any(c["function"]["name"] == "get_weather" and "taipei" in c["function"]["arguments"].lower() for c in calls)
    if not ok:
        sys.exit("[失敗] 沒有回傳 get_weather 的工具呼叫")
    print("[通過] 工具呼叫正常")


if __name__ == "__main__":
    main()
