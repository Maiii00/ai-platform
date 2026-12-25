#!/usr/bin/env python3
"""
從 PokéAPI 抓寶可夢資料到 cache/，連同用得到的特性、屬性、進化鏈、進化道具。

用法：
  python3 fetch-pokemon.py --limit 151    先抓第一世代試跑（約 2 分鐘）
  python3 fetch-pokemon.py                抓全部 1025 隻（約 15 分鐘）
  python3 fetch-pokemon.py --delay 0.5    網路不穩時放慢
"""

import argparse

from pokeapi_common import API, CACHE, fetch_json, is_kept_form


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
        # 蛋群的繁中名稱（全部只有 15 種，靠快取自動去重）
        for group in species.get("egg_groups", []):
            fetch_json(group["url"], args.delay)

        # 超級進化與地區型態：型態本身的資料，以及有繁中名稱的 pokemon-form
        for variety in species["varieties"]:
            if not variety["is_default"] and is_kept_form(variety["pokemon"]["name"]):
                form_pokemon = fetch_json(variety["pokemon"]["url"], args.delay)
                for form in form_pokemon["forms"]:
                    fetch_json(form["url"], args.delay)

        # 特性、屬性、進化鏈大量重複，靠快取自動去重
        for slot in pokemon["abilities"]:
            fetch_json(slot["ability"]["url"], args.delay)
        for slot in pokemon["types"]:
            fetch_json(slot["type"]["url"], args.delay)
        if species.get("evolution_chain"):
            chain = fetch_json(species["evolution_chain"]["url"], args.delay)
            # 進化道具也要抓，語料才會是「水之石」而不是 water-stone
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
