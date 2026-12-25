#!/usr/bin/env python3
"""
cache/ 的寶可夢招式資料 → 招式學習表，一隻一個檔案。

每隻只收一個遊戲：有《朱／紫》就用朱／紫，沒有就用該隻最後有資料的主系列遊戲，
並在文件裡寫明是哪個遊戲（不同遊戲的等級不同，混在一起會答錯）。
學習方式只收升級、招式學習器、遺傳、招式教學。

讀的是 dex 抓的 cache/pokemon/ 與 battle 抓的 cache/move/，kb.yaml 讓這個來源排在 battle 之後。

輸出（--output 預設 build/learnset）：
  build/learnset/learnset-0025-pikachu.md

用法：
  python3 learnset.py
"""

import argparse
import json

from pokeapi_common import CACHE, load, pick, ref_id, name_lines, species_zh

ROOT = CACHE.parent

# 由新到舊；每隻取第一個有資料的遊戲。外傳與招式機制不同的遊戲（阿爾宙斯、Let's Go）不收
GAMES = [
    ("scarlet-violet", "朱／紫"),
    ("sword-shield", "劍／盾"),
    ("brilliant-diamond-shining-pearl", "晶燦鑽石／明亮珍珠"),
    ("ultra-sun-ultra-moon", "究極之日／究極之月"),
    ("sun-moon", "太陽／月亮"),
    ("omega-ruby-alpha-sapphire", "歐米加紅寶石／阿爾法藍寶石"),
    ("x-y", "X／Y"),
    ("black-2-white-2", "黑2／白2"),
    ("black-white", "黑／白"),
    ("heartgold-soulsilver", "心金／魂銀"),
    ("platinum", "白金"),
    ("diamond-pearl", "鑽石／珍珠"),
    ("emerald", "綠寶石"),
    ("firered-leafgreen", "火紅／葉綠"),
    ("ruby-sapphire", "紅寶石／藍寶石"),
    ("crystal", "水晶"),
    ("gold-silver", "金／銀"),
    ("yellow", "皮卡丘"),
    ("red-blue", "紅／綠"),
]
METHODS = [
    ("level-up", "升級可以學會"),
    ("machine", "可以用招式學習器學會"),
    ("egg", "可以透過遺傳學會"),
    ("tutor", "可以向招式教學學會"),
]


def move_zh(ref):
    """招式引用 → 繁中名稱，快取沒有回空字串。"""
    data = load(f"move/{ref_id(ref)}")
    return pick(data["names"]) if data else ""


def build(pid):
    """一隻寶可夢 → (英文代號, 語料文字)；沒有資料回 None。"""
    pokemon = load(f"pokemon/{pid}")
    name = species_zh(pid)
    if not pokemon or not name:
        return None
    have = {d["version_group"]["name"] for m in pokemon["moves"] for d in m["version_group_details"]}
    game = next(((key, label) for key, label in GAMES if key in have), None)
    if not game:
        return None

    learned = {method: {} for method, _ in METHODS}  # 方法 → {招式名稱: 等級}
    for m in pokemon["moves"]:
        move = move_zh(m["move"])
        if not move:
            continue
        for d in m["version_group_details"]:
            method = d["move_learn_method"]["name"]
            if d["version_group"]["name"] == game[0] and method in learned:
                old = learned[method].get(move)
                lv = d["level_learned_at"]
                learned[method][move] = lv if old is None else min(old, lv)

    lines = [
        f"# {name}的招式學習表（全國編號 #{pid}）",
        "",
        "類型：招式學習表",
        f"以下是{name}在《{game[1]}》中可以學會的招式。",
    ]
    for method, verb in METHODS:
        moves = learned[method]
        if not moves:
            continue
        if method == "level-up":
            items = [
                f"{mv}（{'進化時' if lv == 0 else f'等級 {lv}'}）"
                for mv, lv in sorted(moves.items(), key=lambda kv: (kv[1], kv[0]))
            ]
        else:
            items = sorted(moves)
        lines += name_lines(f"{name}在《{game[1]}》{verb}", items)
    return pokemon["name"], "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="PokéAPI 快取 → 招式學習表")
    ap.add_argument("--output", default="build/learnset", help="語料資料夾（相對 rag/pokemon/）")
    args = ap.parse_args()

    out = ROOT / args.output
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):  # 避免已刪除的項目殘留
        old.unlink()
    written = 0
    for path in sorted((CACHE / "pokemon").glob("*.json"), key=lambda p: int(p.stem)):
        pid = int(path.stem)
        built = build(pid) if pid <= 1025 else None
        if not built:
            continue
        en, text = built
        (out / f"learnset-{pid:04d}-{en}.md").write_text(text + "\n", encoding="utf-8")
        written += 1
    print(f"招式學習表：產出 {written} 筆")
    print(f"語料：{out}")


if __name__ == "__main__":
    main()
