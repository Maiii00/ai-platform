#!/usr/bin/env python3
"""
模型評估：用 eval/questions.jsonl 的題目問 LiteLLM 上的模型，依規則評分，結果記到 MLflow（experiment「model-eval」）。

    docker compose run --rm eval                        評估 .env 的 LLM_SERVED_NAME
    docker compose run --rm eval --only 7,8,9           只跑指定題號
    docker compose run --rm eval --min-pass-rate 0.8    低於門檻就以結束碼 1 結束（給閘門用）

每題的 expect（可同時用多個，全部通過才算通過）：
    contains: [...]                 回答要包含每一個字串（不分大小寫）
    contains_any: [...]             回答至少包含其中一個
    forbid: [...]                   回答不可以出現任何一個
    forbid_pattern: [...]           回答不可以符合任何一個正規表示式（多行模式，^ 對每一行生效）
    json_keys: [...]                回答要是 JSON 物件，且有這些鍵
    line_count: N                   回答剛好 N 行（不算空行）
    tool: 名稱                      要呼叫這個工具
    tool_args_contains_any: [...]   工具參數至少包含其中一個
    no_tool: true                   不可以呼叫工具

只用標準函式庫與 mlflow，在 MLflow 映像檔裡執行。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

QUESTIONS = Path(__file__).resolve().parent.parent / "eval" / "questions.jsonl"

TOOLS = {
    "get_weather": {
        "description": "Get current weather for a location.",
        "parameters": {"type": "object", "properties": {"location": {"type": "string"}}, "required": ["location"]},
    },
    "calculator": {
        "description": "Evaluate an arithmetic expression and return the result.",
        "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]},
    },
}


def ask(url: str, key: str, model: str, question: dict, timeout: int) -> tuple[dict, float]:
    """送出一題，回傳 (choices[0].message 與 usage, 耗時秒數)。"""
    body: dict = {"model": model, "messages": [{"role": "user", "content": question["prompt"]}], "max_tokens": 4096}
    if question.get("tools"):
        body["tools"] = [{"type": "function", "function": {"name": n, **TOOLS[n]}} for n in question["tools"]]
        body["tool_choice"] = "auto"
    request = urllib.request.Request(
        f"{url.rstrip('/')}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    start = time.monotonic()
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        data = json.loads(resp.read())
    return {**data["choices"][0]["message"], "usage": data.get("usage") or {}}, time.monotonic() - start


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()


def check(message: dict, expect: dict) -> list[str]:
    """依 expect 檢查回答，回傳沒通過的原因（空清單代表通過）。"""
    content = message.get("content") or ""
    low = content.lower()
    calls = message.get("tool_calls") or []
    names = [c.get("function", {}).get("name") for c in calls]
    args = " ".join(c.get("function", {}).get("arguments") or "" for c in calls)
    problems = []
    for s in expect.get("contains", []):
        if s.lower() not in low:
            problems.append(f"缺少「{s}」")
    if expect.get("contains_any") and not any(s.lower() in low for s in expect["contains_any"]):
        problems.append(f"沒有出現 {expect['contains_any']} 任何一個")
    for s in expect.get("forbid", []):
        if s.lower() in low:
            problems.append(f"出現禁止的「{s}」")
    for pattern in expect.get("forbid_pattern", []):
        match = re.search(pattern, content, re.MULTILINE)
        if match:
            problems.append(f"出現禁止的寫法「{match.group(0).strip()}」")
    if "json_keys" in expect:
        try:
            obj = json.loads(_strip_fence(content))
            missing = [k for k in expect["json_keys"] if not isinstance(obj, dict) or k not in obj]
            if missing:
                problems.append(f"JSON 缺少 {missing}")
        except json.JSONDecodeError:
            problems.append("不是合法的 JSON")
    if "line_count" in expect:
        lines = [line for line in content.splitlines() if line.strip()]
        if len(lines) != expect["line_count"]:
            problems.append(f"有 {len(lines)} 行，要 {expect['line_count']} 行")
    if "tool" in expect and expect["tool"] not in names:
        problems.append(f"沒有呼叫 {expect['tool']}（呼叫了 {names or '無'}）")
    if expect.get("tool_args_contains_any") and not any(
        s.lower() in args.lower() for s in expect["tool_args_contains_any"]
    ):
        problems.append(f"工具參數沒有 {expect['tool_args_contains_any']}")
    if expect.get("no_tool") and calls:
        problems.append(f"不該呼叫工具，卻呼叫了 {names}")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=os.environ.get("EVAL_MODEL"), help="LiteLLM 上的模型名稱")
    parser.add_argument("--url", default=os.environ.get("LITELLM_URL", "http://litellm:4000"))
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--only", default="", help="只跑這些題號，例如 1,4")
    parser.add_argument("--min-pass-rate", type=float, default=None, help="低於這個通過率就以結束碼 1 結束")
    parser.add_argument("--timeout", type=int, default=600, help="每題的逾時秒數")
    args = parser.parse_args()
    if not args.model:
        sys.exit("請用 --model 或環境變數 EVAL_MODEL 指定模型")
    key = os.environ.get("LITELLM_API_KEY") or sys.exit("請設定環境變數 LITELLM_API_KEY")

    questions = [json.loads(line) for line in args.questions.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.only:
        wanted = {int(x) for x in args.only.split(",")}
        questions = [q for q in questions if q["id"] in wanted]

    results, by_category = [], defaultdict(list)
    for q in questions:
        try:
            message, seconds = ask(args.url, key, args.model, q, args.timeout)
            problems = check(message, q["expect"])
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
            message, seconds, problems = {}, 0.0, [f"呼叫失敗：{exc}"]
        tokens = (message.get("usage") or {}).get("completion_tokens") or 0
        row = {
            "id": q["id"],
            "category": q["category"],
            "passed": not problems,
            "problems": problems,
            "seconds": round(seconds, 2),
            "completion_tokens": tokens,
            "content": message.get("content"),
            "tool_calls": message.get("tool_calls"),
        }
        results.append(row)
        by_category[q["category"]].append(row["passed"])
        print(
            f"[{'通過' if row['passed'] else '失敗'}] #{q['id']} {q['category']} {seconds:.1f}s {'；'.join(problems)}",
            flush=True,
        )

    answered = [r for r in results if r["seconds"] > 0]
    metrics = {
        "pass_rate": sum(r["passed"] for r in results) / len(results),
        "latency_mean_s": statistics.mean(r["seconds"] for r in answered) if answered else 0.0,
        "output_tokens_per_s": (
            sum(r["completion_tokens"] for r in answered) / sum(r["seconds"] for r in answered) if answered else 0.0
        ),
    }
    for category, passed in by_category.items():
        metrics[f"pass_rate.{category}"] = sum(passed) / len(passed)
    speed = f"平均 {metrics['latency_mean_s']:.1f}s，{metrics['output_tokens_per_s']:.1f} token/s"
    print(f"通過率 {metrics['pass_rate']:.0%}，{speed}")

    import mlflow

    mlflow.set_experiment("model-eval")
    with mlflow.start_run(run_name=f"{args.model} {time.strftime('%Y-%m-%d %H:%M')}"):
        mlflow.log_params(
            {"model": args.model, "recipe": os.environ.get("EVAL_RECIPE", ""), "questions": len(questions)}
        )
        mlflow.log_metrics({k.replace(".", "_"): v for k, v in metrics.items()})
        mlflow.log_dict({"results": results}, "results.json")

    if args.min_pass_rate is not None and metrics["pass_rate"] < args.min_pass_rate:
        sys.exit(f"[未通過] 通過率 {metrics['pass_rate']:.0%} 低於門檻 {args.min_pass_rate:.0%}")


if __name__ == "__main__":
    main()
