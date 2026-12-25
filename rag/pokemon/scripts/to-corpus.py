#!/usr/bin/env python3
"""
cache/ 的寶可夢資料 → 中文語料，一隻一個檔案。

除了 PokéAPI 原有的欄位，還預先算好兩步才查得到的資訊，讓一次檢索就能回答：
  - 進化：寫成「X 由 Y 進化而來」「X 可以進化成 Z」，不用讀箭頭判斷方向
  - 特性效果：「X 的隱藏特性 Y 的效果：…」
  - 屬性相剋：依 1～2 個屬性相乘算出弱點、抵抗、免疫

不直接用原始 JSON：一隻就 8 萬字元，大多是網址，會洗掉語意。

輸出（--output 預設 build/dex）：
  build/dex/0025-pikachu.md   上傳 Open WebUI 知識庫
  build/dex.jsonl             結構化欄位，給之後的 SQL／自動出題用

用法：
  python3 to-corpus.py                    一隻一段（預設，評測結果較好）
  python3 to-corpus.py --layout sections  用 ## 分成基本資料／進化／圖鑑說明三段
"""

import argparse
import json

from pokeapi_common import (
    CACHE,
    COLOR_ZH,
    EGG_GROUP_ZH,
    GEN_ZH,
    GROWTH_ZH,
    STAT_ZH,
    TYPE_IDS,
    is_kept_form,
    latest_flavor,
    load,
    pick,
    ref_id,
)

ROOT = CACHE.parent

TRIGGER_ZH = {
    "level-up": "升級",
    "trade": "通信交換",
    "use-item": "使用道具",
    "shed": "脫殼",
    "other": "特殊條件",
    "spin": "讓角色原地旋轉",
    "use-move": "使用特定招式",
    "three-critical-hits": "一場戰鬥中擊中要害 3 次",
    "take-damage": "受到一定傷害後經過特定地點",
    "recoil-damage": "累積受到一定的反作用力傷害",
    "strong-style-move": "使用剛猛招式 20 次",
    "agile-style-move": "使用迅疾招式 20 次",
    "three-defeated-bisharp": "打倒 3 隻帶著頭目令牌的劈斬司令",
    "tower-of-darkness": "挑戰惡之塔",
    "tower-of-waters": "挑戰水之塔",
    "gimmighoul-coins": "收集 999 枚索財靈的硬幣",
    "meltan-candies": "餵食 400 顆美錄坦的糖果",
    "in-battle-level-up": "在戰鬥中升級",
}
TIME_ZH = {"day": "白天", "night": "夜晚", "dusk": "黃昏", "full-moon": "滿月之夜"}

# 棲息地與地區圖鑑：快取有繁中名稱就用，沒有才查這兩張表，兩邊都沒有就不寫（避免混入英文）
HABITAT_ZH = {
    "cave": "洞窟",
    "forest": "森林",
    "grassland": "草原",
    "mountain": "山區",
    "rare": "罕見的地方",
    "rough-terrain": "崎嶇地帶",
    "sea": "海洋",
    "urban": "城鎮",
    "waters-edge": "水邊",
}
POKEDEX_ZH = {
    "kanto": "關都圖鑑",
    "original-johto": "城都圖鑑（金／銀）",
    "updated-johto": "城都圖鑑（心金／魂銀）",
    "hoenn": "豐緣圖鑑（紅寶石／藍寶石）",
    "updated-hoenn": "豐緣圖鑑（歐米加紅寶石／阿爾法藍寶石）",
    "original-sinnoh": "神奧圖鑑（鑽石／珍珠）",
    "extended-sinnoh": "神奧圖鑑（白金）",
    "original-unova": "合眾圖鑑（黑／白）",
    "updated-unova": "合眾圖鑑（黑2／白2）",
    "kalos-central": "卡洛斯中央圖鑑",
    "kalos-coastal": "卡洛斯海岸圖鑑",
    "kalos-mountain": "卡洛斯山岳圖鑑",
    "original-alola": "阿羅拉圖鑑（太陽／月亮）",
    "updated-alola": "阿羅拉圖鑑（究極之日／究極之月）",
    "original-melemele": "美樂美樂島圖鑑（太陽／月亮）",
    "updated-melemele": "美樂美樂島圖鑑（究極之日／究極之月）",
    "original-akala": "阿卡拉島圖鑑（太陽／月亮）",
    "updated-akala": "阿卡拉島圖鑑（究極之日／究極之月）",
    "original-ulaula": "烏拉烏拉島圖鑑（太陽／月亮）",
    "updated-ulaula": "烏拉烏拉島圖鑑（究極之日／究極之月）",
    "original-poni": "波尼島圖鑑（太陽／月亮）",
    "updated-poni": "波尼島圖鑑（究極之日／究極之月）",
    "letsgo-kanto": "關都圖鑑（Let's Go！皮卡丘／伊布）",
    "galar": "伽勒爾圖鑑",
    "isle-of-armor": "鎧之孤島圖鑑",
    "crown-tundra": "冠之雪原圖鑑",
    "hisui": "洗翠圖鑑",
    "paldea": "帕底亞圖鑑",
    "kitakami": "北上圖鑑",
    "blueberry": "藍莓圖鑑",
    "lumiose-city": "密阿雷圖鑑",
}


def zh(entries, field="name"):
    """取繁中，沒有就退回英文（沿用原本行為：不去頭尾空白）。"""
    return pick(entries, field, ("zh-hant", "en"), strip=False)


def species_name_map():
    """英文代號 → 繁中名稱，進化鏈用。"""
    names = {}
    for path in (CACHE / "pokemon-species").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        names[data["name"]] = zh(data["names"]) or data["name"]
    return names


def zh_or_table(kind, ref, table):
    """引用的繁中名稱：快取有繁中就用，沒有就查表；兩邊都沒有回空字串，呼叫端就不寫這一項。"""
    data = load(f"{kind}/{ref_id(ref)}")
    return (pick(data["names"]) if data else "") or table.get(ref["name"], "")


def breeding_lines(name_zh, species):
    """
    捕獲、性別、蛋群、孵化、成長速度、初始親密度 → 文件行；沒有資料的欄位不寫。

    孵化只寫週期數：每個週期要走幾步，各代遊戲不同，換算成步數會寫錯。
    """
    lines = []
    if species.get("capture_rate") is not None:
        lines.append(f"{name_zh}的捕獲率：{species['capture_rate']}（範圍 3～255，數字越大越容易捕捉）")
    rate = species.get("gender_rate")
    if rate is not None:
        if rate < 0:
            gender = "沒有性別"
        elif rate == 0:
            gender = "只有公的（公 100%）"
        elif rate == 8:
            gender = "只有母的（母 100%）"
        else:  # gender_rate 是母的比例，以 1/8 為單位
            female = rate * 12.5
            gender = f"公 {100 - female:g}%、母 {female:g}%"
        lines.append(f"{name_zh}的性別比例：{gender}")
    eggs = [zh_or_table("egg-group", g, EGG_GROUP_ZH) for g in species.get("egg_groups", [])]
    eggs = [e for e in eggs if e]
    if eggs == ["未發現"]:
        note = "（進化後才能生蛋）" if species.get("is_baby") else ""
        lines.append(f"{name_zh}的蛋群：未發現，不能生蛋{note}")
    elif eggs:
        lines.append(f"{name_zh}的蛋群：{'、'.join(eggs)}")
    if species.get("hatch_counter") is not None:
        lines.append(f"{name_zh}的孵化週期：{species['hatch_counter']}（數字越大，蛋要走越久才會孵化）")
    growth = GROWTH_ZH.get((species.get("growth_rate") or {}).get("name", ""))
    if growth:
        lines.append(f"{name_zh}的成長速度：{growth[0]}（升到 100 級共需 {growth[1]:,} 經驗值）")
    if species.get("base_happiness") is not None:
        lines.append(f"{name_zh}的初始親密度：{species['base_happiness']}")
    return lines


def kept_forms(species):
    """這隻寶可夢要收的型態 → [(pokemon, pokemon-form)]，快取沒有的略過。"""
    out = []
    for variety in species.get("varieties", []):
        if variety["is_default"] or not is_kept_form(variety["pokemon"]["name"]):
            continue
        pokemon = load(f"pokemon/{ref_id(variety['pokemon'])}")
        if pokemon and pokemon["forms"]:
            form = load(f"pokemon-form/{ref_id(pokemon['forms'][0])}")
            if form:
                out.append((pokemon, form))
    return out


def form_display(name_zh, form):
    """型態的繁中名稱：超級進化用官方全名（超級噴火龍Ｘ），地區型態寫成「六尾（阿羅拉的樣子）」。"""
    label = pick(form.get("form_names") or [])
    if not label:
        return ""
    return label if label.startswith("超級") else f"{name_zh}（{label}）"


# ---------------------------------------------------------------- 進化


def _ref(kind, ref):
    """引用的繁中名稱，快取沒有就用英文代號。"""
    data = load(f"{kind}/{ref_id(ref)}")
    return zh(data["names"]) if data else ref["name"]


def _one_condition(d):
    """一組進化條件 → 中文，所有欄位都列出來。"""
    parts = []
    if d.get("item"):
        parts.append(f"使用{_ref('item', d['item'])}")
    if d.get("min_level"):
        parts.append(f"等級 {d['min_level']}")
    if d.get("min_happiness"):
        parts.append("親密度高")
    if d.get("min_affection"):
        parts.append("好感度高")
    if d.get("known_move_type"):
        parts.append(f"學會{_ref('type', d['known_move_type'])}屬性招式")
    if d.get("location"):
        parts.append("在特定地點")  # 地點只有英文代號，寫出來會混入英文
    if d.get("time_of_day") in TIME_ZH:  # 沒翻譯的時段不寫，避免混入英文
        parts.append(TIME_ZH[d["time_of_day"]])
    if d.get("held_item"):
        parts.append(f"攜帶{_ref('item', d['held_item'])}")

    trigger = d.get("trigger", {}).get("name")
    if trigger == "use-item" and parts:  # 「使用水之石」已經說清楚了
        return "、".join(parts)
    head = TRIGGER_ZH.get(trigger, "特殊條件")  # 沒翻譯的新方式不要露出英文代號
    return head + (f"（{'、'.join(parts)}）" if parts else "")


def evo_condition(details):
    """一條進化的所有方法，用「或」連接（例如葉伊布：苔蘚岩旁升級 或 葉之石）。"""
    if not details:
        return "未知"
    out = []
    for d in details:
        c = _one_condition(d)
        if c not in out:
            out.append(c)
    return " 或 ".join(out)


def walk_evo(node, names):
    """整條進化鏈 → ["A進化後是B（條件：…）", …]。不用箭頭：小模型看不懂方向。"""
    cur = names.get(node["species"]["name"], node["species"]["name"])
    lines = []
    for nxt in node["evolves_to"]:
        child = names.get(nxt["species"]["name"], nxt["species"]["name"])
        lines.append(f"{cur}進化後是{child}（條件：{evo_condition(nxt['evolution_details'])}）")
        lines.extend(walk_evo(nxt, names))
    return lines


def evo_relations(node, target, prev=None):
    """在進化鏈找 target，回傳 (進化前, [進化後…])，每項是 (英文代號, 條件)；找不到回 None。"""
    if node["species"]["name"] == target:
        nexts = [(n["species"]["name"], evo_condition(n["evolution_details"])) for n in node["evolves_to"]]
        return prev, nexts
    for n in node["evolves_to"]:
        found = evo_relations(n, target, (node["species"]["name"], evo_condition(n["evolution_details"])))
        if found:
            return found
    return None


# ---------------------------------------------------------------- 屬性相剋


def defense_multipliers(type_ids):
    """
    防守方 1～2 個屬性 → {攻擊屬性中文名: 倍率}，雙屬性相乘。
    例：龍＋地面被冰打 2 × 2 = 4 倍；被電打 0.5 × 0 = 0 倍。
    """
    mult, names = {}, {}
    for atk_id in TYPE_IDS:
        atk = load(f"type/{atk_id}")
        if atk:
            mult[atk["name"]] = 1.0
            names[atk["name"]] = zh(atk["names"]) or atk["name"]
    for tid in type_ids:
        rel = (load(f"type/{tid}") or {}).get("damage_relations", {})
        for key, factor in (("double_damage_from", 2), ("half_damage_from", 0.5), ("no_damage_from", 0)):
            for r in rel.get(key, []):
                if r["name"] in mult:
                    mult[r["name"]] *= factor
    return {names[k]: v for k, v in mult.items()}


def matchup_lines(name_zh, mult):
    """倍率 → 弱點／抵抗／免疫三句，用使用者常問的「怕」「弱點」「免疫」。"""

    def group(cond):
        by = {}
        for t, m in mult.items():
            if cond(m):
                by.setdefault(m, []).append(t)
        return "；".join(f"{'、'.join(ts)}（{m:g} 倍）" for m, ts in sorted(by.items(), reverse=True))

    weak = group(lambda m: m > 1)
    resist = group(lambda m: 0 < m < 1)
    immune = "、".join(t for t, m in mult.items() if m == 0)
    return [
        f"{name_zh}的弱點（怕的屬性）：{weak}。" if weak else f"{name_zh}沒有弱點。",
        f"{name_zh}能抵抗：{resist}。" if resist else f"{name_zh}沒有能抵抗的屬性。",
        f"{name_zh}對{immune}屬性的招式免疫（0 倍）。" if immune else f"{name_zh}沒有免疫的屬性。",
    ]


# ---------------------------------------------------------------- 組合


def build(idx, names, layout="single"):
    """一隻寶可夢 → (英文代號, 語料文字, 結構化欄位)；快取缺資料回 None。"""
    pokemon = load(f"pokemon/{idx}")
    species = load(f"pokemon-species/{idx}")
    if not pokemon or not species:
        return None

    name_zh = zh(species["names"]) or pokemon["name"]
    title = f"{name_zh}（{pokemon['name'].capitalize()}，全國編號 #{idx}）"

    types, type_ids = [], []
    for slot in sorted(pokemon["types"], key=lambda s: s["slot"]):
        tid = ref_id(slot["type"])
        t = load(f"type/{tid}")
        types.append(zh(t["names"]) if t else slot["type"]["name"])
        type_ids.append(tid)

    abilities, hidden, ability_lines = [], [], []
    for slot in pokemon["abilities"]:
        a = load(f"ability/{ref_id(slot['ability'])}")
        label = zh(a["names"]) if a else slot["ability"]["name"]
        (hidden if slot["is_hidden"] else abilities).append(label)
        effect = latest_flavor(a.get("flavor_text_entries")) if a else ""
        if effect:
            kind = "隱藏特性" if slot["is_hidden"] else "特性"
            ability_lines.append(f"{name_zh}的{kind}{label}的效果：{effect}")

    stats = {STAT_ZH.get(s["stat"]["name"], s["stat"]["name"]): s["base_stat"] for s in pokemon["stats"]}
    effort = {STAT_ZH.get(s["stat"]["name"], s["stat"]["name"]): s["effort"] for s in pokemon["stats"] if s["effort"]}
    base_exp = pokemon.get("base_experience")
    habitat = zh_or_table("pokemon-habitat", species["habitat"], HABITAT_ZH) if species.get("habitat") else ""
    dexes = {}
    for entry in species.get("pokedex_numbers", []):
        if entry["pokedex"]["name"] == "national":  # 標題已經有全國編號
            continue
        label = zh_or_table("pokedex", entry["pokedex"], POKEDEX_ZH)
        if label:
            dexes[label] = entry["entry_number"]

    # 圖鑑說明有幾十個版本，去重後取前三條
    flavors = []
    for e in species["flavor_text_entries"]:
        if e["language"]["name"] != "zh-hant":
            continue
        text = e["flavor_text"].replace("\n", "").replace("\x0c", "").strip()
        if text and text not in flavors:
            flavors.append(text)
        if len(flavors) == 3:
            break

    evo, relations = [], []
    chain = load(f"evolution-chain/{ref_id(species['evolution_chain'])}") if species.get("evolution_chain") else None
    if chain:
        evo = walk_evo(chain["chain"], names)
        found = evo_relations(chain["chain"], species["name"])
        if found:
            prev, nexts = found
            if prev:
                relations.append(f"{name_zh}由{names.get(prev[0], prev[0])}進化而來（條件：{prev[1]}）。")
            else:
                relations.append(f"{name_zh}是最初的型態，沒有進化前。")
            for child, cond in nexts:
                relations.append(f"{name_zh}可以進化成{names.get(child, child)}（條件：{cond}）。")
            if not nexts:
                relations.append(f"{name_zh}不會再進化。")

    color = species.get("color", {}).get("name", "")
    basic = [
        f"{name_zh}的屬性：{'／'.join(types)}",
        f"{name_zh}的顏色：{COLOR_ZH.get(color, color)}",
        f"{name_zh}的分類：{zh(species['genera'], 'genus')}",
        *(
            [f"{name_zh}在{GEN_ZH[species['generation']['name']]}登場"]
            if species.get("generation", {}).get("name") in GEN_ZH
            else []
        ),
        f"{name_zh}的身高 {pokemon['height'] / 10} 公尺，體重 {pokemon['weight'] / 10} 公斤",
        # 一般特性和隱藏特性分兩行寫，和特性檔的「一般特性是…」「隱藏特性是…」用詞一致
        f"{name_zh}的一般特性：{'、'.join(abilities)}",
        f"{name_zh}的隱藏特性：{'、'.join(hidden)}" if hidden else f"{name_zh}沒有隱藏特性",
        f"{name_zh}的種族值：" + "／".join(f"{k} {v}" for k, v in stats.items()) + f"（總和 {sum(stats.values())}）",
        *ability_lines,
        *matchup_lines(name_zh, defense_multipliers(type_ids)),
    ]
    full_chain = ["完整進化鏈：" + "；".join(evo)] if evo else []
    others = list(dict.fromkeys(d for d in (form_display(name_zh, f) for _, f in kept_forms(species)) if d))
    # 數字為主的補充資料放在最後的「其他資料」一節：Open WebUI 會依 ## 切成另一個區塊，
    # 前面的主要內容維持原樣，「黃色的電老鼠」這類描述型的問題才不會被數字稀釋
    extra = [
        *([f"打倒{name_zh}可以獲得的努力值：" + "、".join(f"{k} {v} 點" for k, v in effort.items())] if effort else []),
        *([f"{name_zh}的基礎經驗值：{base_exp}"] if base_exp else []),
        *breeding_lines(name_zh, species),
        *([f"{name_zh}的棲息地：{habitat}"] if habitat else []),
        *([f"{name_zh}的地區圖鑑編號：" + "、".join(f"{k} #{v}" for k, v in dexes.items())] if dexes else []),
        *([f"{name_zh}的其他型態（超級進化、地區型態）：{'、'.join(others)}。"] if others else []),
    ]

    if layout == "sections":
        head = f"{name_zh}（#{idx}）"  # 每節開頭重複名稱，切塊後仍知道在講誰
        lines = [f"# {title}", "", f"## {name_zh}的基本資料", head, *basic]
        if relations or evo:
            lines += ["", f"## {name_zh}的進化", head, *relations, *full_chain]
        if flavors:
            lines += ["", f"## {name_zh}的圖鑑說明", head, *flavors]
    else:
        lines = [f"# {title}", "", *basic]
        if relations:
            lines.append("進化：" + "".join(relations))
        lines += full_chain
        if flavors:
            lines += ["", "圖鑑說明："] + flavors
    if extra:
        lines += ["", f"## {name_zh}的其他資料", *extra]

    text = "\n".join(lines)
    meta = {
        "id": idx,
        "name_zh": name_zh,
        "name_en": pokemon["name"],
        "types": types,
        "color": COLOR_ZH.get(color, color),
        "stats": stats,
        "total": sum(stats.values()),
        "abilities": abilities + hidden,
        "effort": effort,
        "base_experience": base_exp,
        "habitat": habitat,
        "pokedex": dexes,
        "text": text,
    }
    return pokemon["name"], text, meta


def build_form(idx, name_zh, pokemon, display):
    """一個超級進化或地區型態 → 語料文字：屬性、特性、種族值、相剋。"""
    kind = "超級進化" if "-mega" in pokemon["name"] else "地區型態"
    types, type_ids = [], []
    for slot in sorted(pokemon["types"], key=lambda s: s["slot"]):
        tid = ref_id(slot["type"])
        t = load(f"type/{tid}")
        types.append(zh(t["names"]) if t else slot["type"]["name"])
        type_ids.append(tid)
    abilities, hidden, ability_lines = [], [], []
    for slot in pokemon["abilities"]:
        a = load(f"ability/{ref_id(slot['ability'])}")
        if not a or not pick(a["names"]):
            continue
        label = pick(a["names"])
        (hidden if slot["is_hidden"] else abilities).append(label)
        effect = latest_flavor(a.get("flavor_text_entries"))
        if effect:
            ability_lines.append(f"{display}的{'隱藏特性' if slot['is_hidden'] else '特性'}{label}的效果：{effect}")
    stats = {STAT_ZH.get(s["stat"]["name"], s["stat"]["name"]): s["base_stat"] for s in pokemon["stats"]}
    lines = [
        f"# {display}（{pokemon['name']}）",
        "",
        "類型：型態",
        f"{display}是{name_zh}（全國編號 #{idx}）的{kind}。",
        f"{display}的屬性：{'／'.join(types)}",
    ]
    if abilities or hidden:
        lines.append(f"{display}的一般特性：{'、'.join(abilities)}")
        lines.append(f"{display}的隱藏特性：{'、'.join(hidden)}" if hidden else f"{display}沒有隱藏特性")
    lines.append(
        f"{display}的種族值：" + "／".join(f"{k} {v}" for k, v in stats.items()) + f"（總和 {sum(stats.values())}）"
    )
    lines += ability_lines + matchup_lines(display, defense_multipliers(type_ids))
    return "\n".join(lines)


def build_forms(corpus):
    """所有要收的型態，一個型態一個檔案；名稱相同的型態（例如米立龍的三種超級進化）只留一個。"""
    written, seen = 0, set()
    for idx in range(1, 1026):
        species = load(f"pokemon-species/{idx}")
        if not species:
            continue
        name_zh = zh(species["names"]) or species["name"]
        for pokemon, form in kept_forms(species):
            display = form_display(name_zh, form)
            if not display or display in seen:
                continue
            seen.add(display)
            (corpus / f"form-{idx:04d}-{pokemon['name']}.md").write_text(
                build_form(idx, name_zh, pokemon, display) + "\n", encoding="utf-8"
            )
            written += 1
    print(f"型態：產出 {written} 筆")
    print(f"語料：{corpus}")


def main():
    ap = argparse.ArgumentParser(description="PokéAPI 快取 → 中文語料")
    ap.add_argument(
        "--layout", choices=["single", "sections"], default="single", help="single：一隻一段；sections：用 ## 分成三段"
    )
    ap.add_argument("--output", default="build/dex", help="語料資料夾（相對 rag/pokemon/）")
    ap.add_argument("--forms", action="store_true", help="改成產生超級進化與地區型態，一個型態一個檔案")
    args = ap.parse_args()

    corpus = ROOT / args.output
    corpus.mkdir(parents=True, exist_ok=True)
    for old in corpus.glob("*.md"):  # 避免已刪除的項目殘留
        old.unlink()
    if args.forms:
        build_forms(corpus)
        return
    names = species_name_map()
    records = []
    for path in sorted((CACHE / "pokemon").glob("*.json"), key=lambda p: int(p.stem)):
        built = build(int(path.stem), names, args.layout)
        if not built:
            continue
        en, text, meta = built
        (corpus / f"{meta['id']:04d}-{en}.md").write_text(text + "\n", encoding="utf-8")
        records.append(meta)

    # 放在語料資料夾旁邊（build/dex.jsonl），不會被當成語料凍結
    (corpus.parent / f"{corpus.name}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8"
    )

    avg = sum(len(r["text"]) for r in records) / max(len(records), 1)
    print(f"產出 {len(records)} 筆，平均 {avg:.0f} 字元／筆")
    print(f"語料：{corpus}")


if __name__ == "__main__":
    main()
