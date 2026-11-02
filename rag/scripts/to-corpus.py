#!/usr/bin/env python3
"""
把 PokéAPI 的原始 JSON 攤平成可讀的中文語料，一隻一個檔案。

為什麼不直接把 JSON 丟進向量庫：
原始 JSON 一隻就 8 萬字元，絕大多數是 URL 引用。嵌入模型會被
那堆 https://pokeapi.co/... 洗掉語意，檢索品質會非常差。

輸出：
  corpus/0025-pikachu.md   給 Open WebUI 知識庫上傳
  corpus.jsonl             給第二階段自建管線用（含 metadata）

用法：
  python3 to-corpus.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache"
CORPUS = ROOT / "corpus"

STAT_ZH = {
    "hp": "HP", "attack": "攻擊", "defense": "防禦",
    "special-attack": "特攻", "special-defense": "特防", "speed": "速度",
}


def load(rel):
    path = CACHE / f"{rel}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def zh(entries, field="name"):
    """從 PokéAPI 的多語言清單裡取繁中，沒有就退回英文。"""
    for want in ("zh-Hant", "en"):
        for e in entries or []:
            if e.get("language", {}).get("name") == want:
                return e[field].replace("\n", "").replace("\x0c", "")
    return ""


def species_name_map():
    """英文代號 → 繁中名稱，進化鏈要用。"""
    names = {}
    for path in (CACHE / "pokemon-species").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        names[data["name"]] = zh(data["names"]) or data["name"]
    return names


def evo_condition(details):
    if not details:
        return "未知"
    d = details[0]
    trigger = d.get("trigger", {}).get("name")
    if d.get("item"):
        item = load("item/" + d["item"]["url"].rstrip("/").rsplit("/", 1)[-1])
        return f"使用{zh(item['names']) if item else d['item']['name']}"
    if d.get("min_level"):
        return f"等級 {d['min_level']}"
    if d.get("min_happiness"):
        return "親密度提升"
    if trigger == "trade":
        return "通信交換"
    return trigger or "未知"


def walk_evo(node, names):
    cur = names.get(node["species"]["name"], node["species"]["name"])
    lines = []
    for nxt in node["evolves_to"]:
        child = names.get(nxt["species"]["name"], nxt["species"]["name"])
        lines.append(f"{cur} →（{evo_condition(nxt['evolution_details'])}）→ {child}")
        lines.extend(walk_evo(nxt, names))
    return lines


def build(idx, names):
    pokemon = load(f"pokemon/{idx}")
    species = load(f"pokemon-species/{idx}")
    if not pokemon or not species:
        return None

    name_zh = zh(species["names"]) or pokemon["name"]
    title = f"{name_zh}（{pokemon['name'].capitalize()}，全國編號 #{idx}）"

    types = []
    for slot in sorted(pokemon["types"], key=lambda s: s["slot"]):
        t = load("type/" + slot["type"]["url"].rstrip("/").rsplit("/", 1)[-1])
        types.append(zh(t["names"]) if t else slot["type"]["name"])

    abilities, hidden = [], []
    for slot in pokemon["abilities"]:
        a = load("ability/" + slot["ability"]["url"].rstrip("/").rsplit("/", 1)[-1])
        label = zh(a["names"]) if a else slot["ability"]["name"]
        (hidden if slot["is_hidden"] else abilities).append(label)

    stats = {STAT_ZH.get(s["stat"]["name"], s["stat"]["name"]): s["base_stat"]
             for s in pokemon["stats"]}

    # 圖鑑敘述可能有幾十個版本，去重後取三條就夠一個 chunk
    seen, flavors = set(), []
    for e in species["flavor_text_entries"]:
        if e["language"]["name"] != "zh-Hant":
            continue
        text = e["flavor_text"].replace("\n", "").replace("\x0c", "").strip()
        if text and text not in seen:
            seen.add(text)
            flavors.append(text)
        if len(flavors) == 3:
            break

    evo = []
    if species.get("evolution_chain"):
        chain = load("evolution-chain/"
                     + species["evolution_chain"]["url"].rstrip("/").rsplit("/", 1)[-1])
        if chain:
            evo = walk_evo(chain["chain"], names)

    lines = [
        f"# {title}", "",
        f"屬性：{'／'.join(types)}",
        f"分類：{zh(species['genera'], 'genus')}",
        f"身高 {pokemon['height'] / 10} 公尺，體重 {pokemon['weight'] / 10} 公斤",
        f"特性：{'、'.join(abilities)}" + (f"（隱藏特性：{'、'.join(hidden)}）" if hidden else ""),
        "種族值：" + "／".join(f"{k} {v}" for k, v in stats.items())
        + f"（總和 {sum(stats.values())}）",
    ]
    if evo:
        lines.append("進化：" + "；".join(evo))
    if flavors:
        lines += ["", "圖鑑說明："] + flavors

    text = "\n".join(lines)
    meta = {
        "id": idx, "name_zh": name_zh, "name_en": pokemon["name"],
        "types": types, "stats": stats, "total": sum(stats.values()),
        "abilities": abilities + hidden, "text": text,
    }
    return pokemon["name"], text, meta


def main():
    CORPUS.mkdir(parents=True, exist_ok=True)
    names = species_name_map()
    records = []

    for path in sorted((CACHE / "pokemon").glob("*.json"),
                       key=lambda p: int(p.stem)):
        built = build(int(path.stem), names)
        if not built:
            continue
        en, text, meta = built
        (CORPUS / f"{meta['id']:04d}-{en}.md").write_text(text + "\n", encoding="utf-8")
        records.append(meta)

    (ROOT / "corpus.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8")

    avg = sum(len(r["text"]) for r in records) / max(len(records), 1)
    print(f"產出 {len(records)} 筆，平均 {avg:.0f} 字元／筆")
    print(f"語料：{CORPUS}")


if __name__ == "__main__":
    main()
