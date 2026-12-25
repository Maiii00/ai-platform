#!/usr/bin/env python3
"""
cache/ 的資料 → 彙整清單，一份清單一個檔案。

「有哪些水／冰雙屬性的寶可夢」「哪些寶可夢用雷之石進化」這類問題的答案散在幾十份文件裡，
檢索一次只拿得到 Top K 份，湊不齊。事先把名單整理好，一次檢索就能回答。

讀的是 dex 抓的 cache/pokemon/、pokemon-species/、evolution-chain/、type/、item/，
kb.yaml 讓這個來源排在 battle 之後（battle 又排在 dex 之後）。

輸出（--output 預設 build/summary）：
  summary-type-water.md      水屬性：純水屬性、水和其他屬性的組合
  summary-evo-thunder-stone.md   用雷之石進化的寶可夢
  summary-legendary.md / summary-mythical.md / summary-baby.md
  summary-stats-gen-1.md     第一世代各項種族值前 10 名；summary-stats-all.md 全部前 20 名
  summary-color-yellow.md    黃色的寶可夢
  summary-gen-1.md           第一世代登場的寶可夢
  summary-egg-monster.md     蛋群是怪獸的寶可夢

用法：
  python3 summary.py
"""

import argparse
import json
from collections import defaultdict

from pokeapi_common import CACHE, COLOR_ZH, EGG_GROUP_ZH, GEN_ZH, STAT_ZH, TYPE_IDS, load, name_lines, pick, ref_id

ROOT = CACHE.parent
STAT_ORDER = ["hp", "attack", "defense", "special-attack", "special-defense", "speed"]
TOP_GEN, TOP_ALL = 10, 20


def load_all():
    """1～1025 號 → 每隻的繁中名稱、屬性、顏色、世代、種族值、傳說／幻之／寶寶。"""
    rows = []
    for pid in range(1, 1026):
        pokemon, species = load(f"pokemon/{pid}"), load(f"pokemon-species/{pid}")
        if not pokemon or not species or not pick(species["names"]):
            continue
        stats = {s["stat"]["name"]: s["base_stat"] for s in pokemon["stats"]}
        stats["total"] = sum(stats.values())
        rows.append(
            {
                "id": pid,
                "slug": species["name"],
                "name": pick(species["names"]),
                "types": [ref_id(t["type"]) for t in sorted(pokemon["types"], key=lambda t: t["slot"])],
                "color": COLOR_ZH.get(species["color"]["name"], ""),
                "gen": GEN_ZH.get(species["generation"]["name"], ""),
                "stats": stats,
                "legendary": species["is_legendary"],
                "mythical": species["is_mythical"],
                "baby": species["is_baby"],
                "chain": ref_id(species["evolution_chain"]) if species.get("evolution_chain") else None,
                "eggs": {g["name"]: ref_id(g) for g in species.get("egg_groups", [])},  # 代號 → ID
            }
        )
    return rows


def type_name(tid):
    data = load(f"type/{tid}")
    return pick(data["names"]) if data else ""


def doc(title, lines):
    return "\n".join([f"# {title}", "", "類型：彙整清單", *lines])


def by_type(rows):
    """每個屬性一份：純屬性，以及和其他屬性的每一種組合。"""
    for tid in TYPE_IDS:
        me = type_name(tid)
        data = load(f"type/{tid}")
        if not me or not data:
            continue
        pure = [r["name"] for r in rows if r["types"] == [tid]]
        lines = [f"以下是{me}屬性寶可夢的名單（不含超級進化與地區型態）。"]
        lines += name_lines(f"只有{me}一個屬性的寶可夢", pure)
        for other in TYPE_IDS:
            if other == tid or not type_name(other):
                continue
            both = [r["name"] for r in rows if set(r["types"]) == {tid, other}]
            lines += name_lines(f"同時有{me}屬性和{type_name(other)}屬性的寶可夢", both)
        yield f"type-{data['name']}", doc(f"{me}屬性的寶可夢名單", lines)


def by_evolution_item(rows):
    """每個進化道具一份：使用道具進化、攜帶道具通信交換進化。"""
    names = {r["slug"]: r["name"] for r in rows}
    used, held = defaultdict(list), defaultdict(list)

    def walk(node):
        for nxt in node["evolves_to"]:
            a, b = names.get(node["species"]["name"]), names.get(nxt["species"]["name"])
            for d in nxt["evolution_details"]:
                for key, bucket in (("item", used), ("held_item", held)):
                    if d.get(key) and a and b and (a, b) not in bucket[ref_id(d[key])]:
                        bucket[ref_id(d[key])].append((a, b))
            walk(nxt)

    for cid in sorted({r["chain"] for r in rows if r["chain"]}):
        chain = load(f"evolution-chain/{cid}")
        if chain:
            walk(chain["chain"])
    for iid in sorted(set(used) | set(held)):
        item = load(f"item/{iid}")
        zh = pick(item["names"]) if item else ""
        if not zh:
            continue
        lines = []
        for verb, pairs in ((f"使用{zh}", used.get(iid, [])), (f"攜帶{zh}（通信交換或升級時）", held.get(iid, []))):
            # 不用箭頭：小模型看不懂方向。分成進化後、進化前兩份名單，再逐對寫成完整句子
            lines += name_lines(f"{verb}進化而來的寶可夢（進化後）", [b for _, b in pairs])
            lines += name_lines(f"{verb}才能進化的寶可夢（進化前）", [a for a, _ in pairs])
            lines += [f"{a}{verb}進化後是{b}。" for a, b in pairs]
        yield f"evo-{item['name']}", doc(f"用{zh}進化的寶可夢", lines)


def by_flag(rows):
    """傳說、幻之、寶寶寶可夢，依世代分行。"""
    for key, label in (("legendary", "傳說的寶可夢"), ("mythical", "幻之寶可夢"), ("baby", "寶寶寶可夢")):
        lines = [f"以下是全部的{label}，依登場世代列出。"]
        for gen in GEN_ZH.values():
            lines += name_lines(f"{gen}的{label}", [r["name"] for r in rows if r[key] and r["gen"] == gen])
        yield key, doc(f"{label}名單", lines)
        # 每個世代另外一份：九個世代寫在同一份時，小模型會讀錯行
        for n, gen in enumerate(GEN_ZH.values(), 1):
            names = [r["name"] for r in rows if r[key] and r["gen"] == gen]
            if names:
                yield f"{key}-gen-{n}", doc(f"{gen}的{label}", name_lines(f"{gen}登場的{label}", names))


def stat_lines(prefix, rows, top):
    lines = []
    for key in STAT_ORDER + ["total"]:
        label = "種族值總和" if key == "total" else STAT_ZH[key]
        best = sorted(rows, key=lambda r: (-r["stats"][key], r["id"]))[:top]
        lines.append(
            f"{prefix}{label}最高的 {top} 隻寶可夢：" + "、".join(f"{r['name']} {r['stats'][key]}" for r in best) + "。"
        )
    return lines


def by_stats(rows):
    """各世代各項種族值前 10 名，以及全部寶可夢前 20 名。"""
    for n, gen in enumerate(GEN_ZH.values(), 1):
        members = [r for r in rows if r["gen"] == gen]
        if members:
            yield (
                f"stats-gen-{n}",
                doc(
                    f"{gen}寶可夢的種族值排行",
                    [
                        f"以下是{gen}寶可夢各項種族值的排行（不含超級進化與地區型態）。",
                        *stat_lines(gen, members, TOP_GEN),
                    ],
                ),
            )
    yield (
        "stats-all",
        doc(
            "全部寶可夢的種族值排行",
            [
                "以下是全國圖鑑 1～1025 號寶可夢各項種族值的排行（不含超級進化與地區型態）。",
                *stat_lines("全部寶可夢中", rows, TOP_ALL),
            ],
        ),
    )


def by_nature(rows):
    """性格一覽：每個能力由哪些性格提高（並寫出降低的能力）。"""
    natures = [n for n in (load(f"nature/{i}") for i in range(1, 26)) if n and pick(n["names"])]
    if not natures:
        return
    lines = ["以下是全部性格對能力的影響：提高的能力 +10%，降低的能力 -10%。"]
    for key in STAT_ORDER[1:]:  # HP 不受性格影響
        up = [
            f"{pick(n['names'])}（降低{STAT_ZH[n['decreased_stat']['name']]}）"
            for n in natures
            if n.get("increased_stat") and n["increased_stat"]["name"] == key
        ]
        lines += name_lines(f"提高{STAT_ZH[key]}的性格", up)
    lines += name_lines("不改變能力的性格", [pick(n["names"]) for n in natures if not n.get("increased_stat")])
    yield "natures", doc("性格一覽", lines)
    # 每項能力另外一份：只有總表時，常被單一性格的檔案擠出檢索結果
    for key in STAT_ORDER[1:]:
        up = [
            f"{pick(n['names'])}（降低{STAT_ZH[n['decreased_stat']['name']]}）"
            for n in natures
            if n.get("increased_stat") and n["increased_stat"]["name"] == key
        ]
        yield f"natures-{key}", doc(f"提高{STAT_ZH[key]}的性格", name_lines(f"會提高{STAT_ZH[key]}的性格", up))


def by_generation(rows):
    """每個世代一份：這個世代新登場的寶可夢（依全國編號）。"""
    for n, gen in enumerate(GEN_ZH.values(), 1):
        names = [r["name"] for r in rows if r["gen"] == gen]
        if names:
            yield (
                f"gen-{n}",
                doc(
                    f"{gen}登場的寶可夢",
                    [
                        f"以下是在{gen}首次登場的寶可夢，共 {len(names)} 隻（依全國編號排列）。",
                        *name_lines(f"{gen}登場的寶可夢", names),
                    ],
                ),
            )


def egg_group_name(slug, gid):
    """蛋群 → 繁中名稱：快取有就用，沒有就查表。"""
    data = load(f"egg-group/{gid}") if gid else None
    return (pick(data["names"]) if data else "") or EGG_GROUP_ZH.get(slug, "")


def by_egg_group(rows):
    """每個蛋群一份：同一個蛋群的寶可夢可以互相生蛋（性別要一公一母）。"""
    ids = {slug: gid for r in rows for slug, gid in r["eggs"].items()}
    for slug in EGG_GROUP_ZH:
        zh = egg_group_name(slug, ids.get(slug))
        names = [r["name"] for r in rows if slug in r["eggs"]]
        if not zh or not names:
            continue
        if slug == "no-eggs":
            head = [f"蛋群是{zh}的寶可夢不能生蛋，共 {len(names)} 隻。寶寶寶可夢要進化後才能生蛋。"]
        elif slug == "ditto":
            head = [f"{zh}蛋群只有百變怪。百變怪可以和未發現以外所有蛋群的寶可夢生蛋。"]
        else:
            head = [f"蛋群是{zh}的寶可夢可以互相生蛋（要一公一母），共 {len(names)} 隻。"]
        yield f"egg-{slug}", doc(f"蛋群是{zh}的寶可夢", [*head, *name_lines(f"蛋群是{zh}的寶可夢", names)])


def by_color(rows):
    for slug, zh in COLOR_ZH.items():
        yield (
            f"color-{slug}",
            doc(f"{zh}的寶可夢", name_lines(f"圖鑑顏色是{zh}的寶可夢", [r["name"] for r in rows if r["color"] == zh])),
        )


def main():
    ap = argparse.ArgumentParser(description="PokéAPI 快取 → 彙整清單")
    ap.add_argument("--output", default="build/summary", help="語料資料夾（相對 rag/pokemon/）")
    args = ap.parse_args()

    out = ROOT / args.output
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):  # 避免已刪除的項目殘留
        old.unlink()
    rows = load_all()
    count = defaultdict(int)
    for kind, maker in (
        ("屬性", by_type),
        ("進化道具", by_evolution_item),
        ("傳說／幻之／寶寶", by_flag),
        ("種族值排行", by_stats),
        ("顏色", by_color),
        ("性格", by_nature),
        ("登場世代", by_generation),
        ("蛋群", by_egg_group),
    ):
        for slug, text in maker(rows):
            (out / f"summary-{slug}.md").write_text(text + "\n", encoding="utf-8")
            count[kind] += 1
    print("彙整清單：" + "、".join(f"{k} {v} 份" for k, v in count.items()))
    print(f"語料：{out}")


if __name__ == "__main__":
    main()
