#!/usr/bin/env python3
"""
把審核過的 prompts.csv 轉成 Unsloth 訓練用的 JSONL。

只會採用 status 欄填 ok 的資料列。

輸出 ChatML 格式，一行一筆：
  {"messages":[{"role":"user",...},{"role":"assistant",...}]}

刻意不使用 system 角色——Gemma 系列的對話模板對 system 訊息的支援
不一致，把指令併進 user 訊息裡最不容易出錯。

用法：
  python3 to-jsonl.py prompts.csv
  python3 to-jsonl.py prompts.csv --eval 10 --outdir .
"""

import argparse
import csv
import json
import random
import sys
from pathlib import Path

# ============================================================
# 指令包裝
#
# 重要：訓練時模型看到什麼格式，實際使用時就必須收到同樣的格式。
# 之後要把 Open WebUI 的「圖片提示詞生成」模板
# （設定項 task.image.prompt_template）改成和這裡一致，
# 只是把 {request} 換成 Open WebUI 的變數寫法。
# ============================================================
WRAPPER = (
    "Convert the user's image request into one English SDXL prompt.\n"
    "Output only comma-separated English tags, lowercase, on a single line.\n"
    "\n"
    "Request: {request}"
)


def build_messages(zh_request, en_prompt):
    return {
        "messages": [
            {"role": "user", "content": WRAPPER.format(request=zh_request)},
            {"role": "assistant", "content": en_prompt},
        ]
    }


def write_jsonl(path, records):
    with open(path, "w", encoding="utf-8") as handle:
        for record in records:
            # ensure_ascii=False 讓中文以原樣寫入，方便人工檢查
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description="prompts.csv 轉訓練用 JSONL")
    parser.add_argument("csv_path", help="來源 CSV")
    parser.add_argument("--eval", type=int, default=10,
                        help="抽出幾筆當驗證集，不參與訓練（預設 10，填 0 表示不切）")
    parser.add_argument("--seed", type=int, default=42,
                        help="亂數種子，固定才能重現同樣的切分（預設 42）")
    parser.add_argument("--outdir", default=None,
                        help="輸出資料夾，預設與來源 CSV 同一層")
    args = parser.parse_args()

    csv_path = Path(args.csv_path)
    outdir = Path(args.outdir) if args.outdir else csv_path.parent

    rows = []
    skipped = 0
    with open(csv_path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if (row.get("status") or "").strip().lower() != "ok":
                skipped += 1
                continue
            zh = (row.get("zh_request") or "").strip()
            en = (row.get("en_prompt") or "").strip()
            if not zh or not en:
                skipped += 1
                continue
            rows.append(build_messages(zh, en))

    if not rows:
        sys.exit("沒有任何 status=ok 且兩欄都有內容的資料列，請先檢查 CSV。")

    random.Random(args.seed).shuffle(rows)

    eval_count = min(args.eval, len(rows) - 1) if args.eval > 0 else 0
    eval_rows = rows[:eval_count]
    train_rows = rows[eval_count:]

    train_path = outdir / "train.jsonl"
    write_jsonl(train_path, train_rows)
    print(f"訓練集 {len(train_rows):>3} 筆 → {train_path}")

    if eval_rows:
        eval_path = outdir / "eval.jsonl"
        write_jsonl(eval_path, eval_rows)
        print(f"驗證集 {len(eval_rows):>3} 筆 → {eval_path}")

    if skipped:
        print(f"略過   {skipped:>3} 筆（status 不是 ok，或欄位空白）")

    print("\n第一筆長這樣：")
    print(json.dumps(train_rows[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
