#!/usr/bin/env python3
"""
從 Open WebUI 的 webui.db 匯出「中文需求 → 英文提示詞」配對。

資料存放位置（已對照 Open WebUI 0.11.4 的實際資料庫確認）：
  file.meta → data.prompt      實際送給 ComfyUI 的提示詞
  file.meta → data.chat_id     所屬對話
  file.meta → data.message_id  產生這張圖的那則訊息

注意：message_id 要到 chat 表的 chat 欄位（一整包 JSON）裡的
history.messages 去找，不能用 chat_message 表——那張表的 id 是
「chat_id-message_id」的複合格式，而且不一定含有舊對話的訊息。

用法：
  python3 export-webui-pairs.py webui.db webui-pairs.csv

取得 webui.db 的方式（在 ~/ai-platform 執行）：
  sudo docker compose cp open-webui:/app/backend/data/webui.db ~/webui-copy.db
  sudo chown "$USER" ~/webui-copy.db
"""

import csv
import json
import re
import sqlite3
import sys

# 中日韓文字範圍，用來判斷提示詞裡是不是混到中文
CJK = re.compile(r"[一-鿿]")


def load_messages(conn):
    """把所有對話的訊息讀進記憶體，用 (chat_id, message_id) 當索引。"""
    messages = {}
    for chat_id, blob in conn.execute("SELECT id, chat FROM chat"):
        if not blob:
            continue
        try:
            data = json.loads(blob)
        except json.JSONDecodeError:
            continue
        history = (data.get("history") or {}).get("messages") or {}
        for message_id, message in history.items():
            messages[(chat_id, message_id)] = message
    return messages


def find_user_request(messages, chat_id, message_id):
    """從指定訊息沿 parentId 往上走，找到最近的一則使用者訊息。"""
    message = messages.get((chat_id, message_id))
    seen = set()
    while message is not None:
        if message.get("role") == "user":
            return (message.get("content") or "").strip()
        parent = message.get("parentId")
        if parent is None or parent in seen:
            break
        seen.add(parent)
        message = messages.get((chat_id, parent))
    return None


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    db_path, out_path = sys.argv[1], sys.argv[2]

    conn = sqlite3.connect(db_path)
    messages = load_messages(conn)

    rows = []
    stats = {"total": 0, "no_request": 0, "edit": 0, "cjk": 0, "duplicate": 0}
    seen_prompts = set()

    for meta in conn.execute("SELECT meta FROM file"):
        if not meta[0]:
            continue
        data = (json.loads(meta[0]).get("data") or {})
        prompt = (data.get("prompt") or "").strip()
        if not prompt:
            continue
        stats["total"] += 1

        request = find_user_request(messages, data.get("chat_id"), data.get("message_id"))
        if not request:
            stats["no_request"] += 1
            continue

        # 修圖時 Open WebUI 直接把使用者原文當提示詞，不經英文轉換，不能當訓練資料
        if prompt == request:
            stats["edit"] += 1
            continue

        # 提示詞混到中文是微調要解決的問題，保留下來供檢視，但標記不進訓練
        has_cjk = bool(CJK.search(prompt))
        if has_cjk:
            stats["cjk"] += 1

        if prompt in seen_prompts:
            stats["duplicate"] += 1
            continue
        seen_prompts.add(prompt)

        rows.append((request, prompt, has_cjk))

    conn.close()

    # 欄位與 prompts.csv 一致，方便兩邊合併
    with open(out_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "category", "request", "en_prompt", "source", "status", "format"])
        for index, (request, prompt, has_cjk) in enumerate(rows, start=1):
            # category 留空，由人工填（icon/background/symbol/loading/transition/ui）
            # status 標 cjk 的不會被 aip preprocess 採用，它只收 ok
            writer.writerow([f"w{index}", "", request, prompt, "webui",
                             "cjk" if has_cjk else "", "tags"])

    print(f"有提示詞的圖片     {stats['total']}")
    print(f"  找不到使用者訊息 {stats['no_request']}")
    print(f"  修圖（原文直送） {stats['edit']}")
    print(f"  提示詞含中文     {stats['cjk']}（已保留，status 標 cjk）")
    print(f"  重複             {stats['duplicate']}")
    print(f"可用              {len(rows)}")
    print(f"已寫入            {out_path}")


if __name__ == "__main__":
    main()
