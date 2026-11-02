#!/usr/bin/env python3
"""
從 PokéAPI 抓取寶可夢資料，存成本地快取。

用法：
  python3 fetch-pokemon.py --limit 151    先抓第一世代試跑（約 2 分鐘）
  python3 fetch-pokemon.py                抓全部 1025 隻（約 15 分鐘）
  python3 fetch-pokemon.py --delay 0.5    網路不穩時放慢
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://pokeapi.co/api/v2"
CACHE = Path(__file__).resolve().parent.parent / "cache"
UA = "ai-platform-rag-study/1.0 (internal research)"

def cache_path(url):
    rel = url.split("/api/v2/", 1)[1].strip("/")
    return CACHE / f"{rel}.json"


def fetch_json(url, delay, retries=3):
    path = cache_path(url)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))

    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as err:
            wait = delay * (4 ** attempt)   # 0.3 → 1.2 → 4.8 秒，指數退避
            print(f"\n  ! {url} 失敗（{err}），{wait:.1f} 秒後重試", file=sys.stderr)
            time.sleep(wait)
    else:
        raise RuntimeError(f"重試 {retries} 次仍失敗：{url}")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    time.sleep(delay)   # 只有真的送出請求才等
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=1025,
                    help="抓到第幾號為止（預設 1025，第九世代結尾）")
    ap.add_argument("--delay", type=float, default=0.3,
                    help="每個請求後暫停幾秒（預設 0.3）")
    args = ap.parse_args()

    for i in range(1, args.limit + 1):
        pokemon = fetch_json(f"{API}/pokemon/{i}", args.delay)
        species = fetch_json(f"{API}/pokemon-species/{i}", args.delay)
        print(f"[{i}/{args.limit}] {pokemon['name']}")

        # 特性、屬性、進化鏈大量重複，靠快取自動去重
        for slot in pokemon["abilities"]:
            fetch_json(slot["ability"]["url"], args.delay)
        for slot in pokemon["types"]:
            fetch_json(slot["type"]["url"], args.delay)
        if species.get("evolution_chain"):
            chain = fetch_json(species["evolution_chain"]["url"], args.delay)
            # 進化道具名稱也要中文，否則語料會出現 thunder-stone 這種英文
            stack = [chain["chain"]]
            while stack:
                node = stack.pop()
                for nxt in node["evolves_to"]:
                    for d in nxt["evolution_details"]:
                        if d.get("item"):
                            fetch_json(d["item"]["url"], args.delay)
                    stack.append(nxt)

    print(f"\n完成。快取位置：{CACHE}")


if __name__ == "__main__":
    main()
