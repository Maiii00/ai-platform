#!/usr/bin/env python3
"""
PokéAPI 的招式、特性、道具、屬性 → 中文語料（一筆一個檔案），外加屬性相剋表。

寫成以名稱開頭的完整句子（「蠻力是格鬥屬性的物理招式…」「使用蠻力後，自己的攻擊降低 1 階」），
和使用者的問法一致，檢索與小模型生成都比較準。沒有繁中名稱的項目會略過，避免混入英文。

和 fetch-pokemon.py 共用 cache/，已經抓過的資料不會重抓。

用法：
  python3 pokeapi-resources.py fetch                          抓全部四種（第一次約 20 分鐘）
  python3 pokeapi-resources.py fetch --resources move,type    只抓指定的種類
  python3 pokeapi-resources.py build                          產生語料與 type-chart.json

輸出（--output 預設 build/battle）：
  build/battle/move-0085-thunderbolt.md   上傳 Open WebUI 知識庫
  build/type-chart.json                   18×18 攻擊倍率，給之後的 agent 當工具（不進知識庫）
"""

import argparse
import functools
import json
import time
import urllib.request

from pokeapi_common import (
    API,
    CACHE,
    GEN_ZH,
    STAT_ZH,
    TYPE_IDS,
    UA,
    fetch_json,
    latest_flavor,
    load,
    pick,
    ref_id,
    species_zh,
)

ROOT = CACHE.parent
# berry 只補充到道具文件（樹果本身已經是道具），不另外產生文件
RESOURCES = ("move", "ability", "item", "type", "nature", "berry", "generation", "region")
LABEL = {
    "move": "招式",
    "ability": "特性",
    "item": "道具",
    "type": "屬性",
    "nature": "性格",
    "generation": "世代",
    "region": "地區",
}

# PokéAPI 沒有繁中的名稱，手動對照；不在表裡的就不寫
AILMENT_ZH = {
    "paralysis": "麻痺",
    "sleep": "睡眠",
    "freeze": "冰凍",
    "burn": "灼傷",
    "poison": "中毒",
    "confusion": "混亂",
    "infatuation": "著迷",
    "trap": "無法逃走",
    "yawn": "下回合陷入睡眠",
    "leech-seed": "被寄生",
    "perish-song": "3 回合後倒下",
}
# 招式目標屬於「自己這一方」的，其餘都是對手
SELF_TARGETS = {"user", "user-and-allies", "users-field", "ally", "user-or-ally", "all-allies"}
RELATION_KEYS = (
    "double_damage_to",
    "half_damage_to",
    "no_damage_to",
    "double_damage_from",
    "half_damage_from",
    "no_damage_from",
)
# 招式的作用對象；雙打時最容易問的「會不會打到隊友」直接寫進去
TARGET_ZH = {
    "selected-pokemon": "選擇的一隻寶可夢",
    "user": "自己",
    "all-opponents": "對手全體（雙打時不會打到隊友）",
    "all-other-pokemon": "自己以外的全部寶可夢（雙打時也會打到隊友）",
    "entire-field": "整個場地",
    "users-field": "自己這一方的場地",
    "opponents-field": "對手那一方的場地",
    "selected-pokemon-me-first": "選擇的一隻對手",
    "user-and-allies": "自己和隊友",
    "random-opponent": "隨機一隻對手",
    "specific-move": "特定的招式",
    "all-pokemon": "場上全部寶可夢（包含自己）",
    "ally": "隊友",
    "all-allies": "所有隊友",
    "user-or-ally": "自己或隊友",
    "fainting-pokemon": "倒下的寶可夢",
}
# 道具：投擲的追加效果，以及幾個使用者會問的屬性（其他屬性對回答沒幫助，不寫）
FLING_ZH = {
    "berry-effect": "發動樹果的效果",
    "herb-effect": "發動香草的效果",
    "flinch": "使對手畏縮",
    "paralyze": "使對手麻痺",
    "poison": "使對手中毒",
    "badly-poison": "使對手中劇毒",
    "burn": "使對手灼傷",
}
ATTRIBUTE_ZH = {
    "holdable": "可以讓寶可夢攜帶",
    "consumable": "使用後會消耗",
    "usable-in-battle": "可以在對戰中使用",
    "usable-overworld": "可以在對戰以外使用",
}
# 「哪些寶可夢能學」只看朱／紫，不同遊戲的等級才不會混在一起；名單太長只列前面幾隻
LEARN_GAME = "scarlet-violet"
LEARNER_LIMIT = 60


# ---------------------------------------------------------------- 抓取


def list_all(resource, delay):
    """某種資源的完整清單。清單不快取，每次 fetch 都重抓，PokéAPI 新增的項目才抓得到。"""
    req = urllib.request.Request(f"{API}/{resource}?limit=100000", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        results = json.loads(resp.read().decode("utf-8"))["results"]
    time.sleep(delay)
    return results


def cmd_fetch(args):
    """抓清單裡的每一筆，以及轉換時會用到的招式分類、道具分類。"""
    for resource in args.resources:
        entries = list_all(resource, args.delay)
        print(f"{resource}：共 {len(entries)} 筆", flush=True)
        for i, entry in enumerate(entries, 1):
            data = fetch_json(entry["url"], args.delay)
            if resource == "move" and data.get("damage_class"):
                fetch_json(data["damage_class"]["url"], args.delay)  # 物理／特殊／變化
            if resource == "item" and data.get("category"):
                fetch_json(data["category"]["url"], args.delay)  # 約 50 種
            if resource == "berry":  # 硬度與口味的名稱（新的樹果沒有硬度）
                if data.get("firmness"):
                    fetch_json(data["firmness"]["url"], args.delay)
                for flavor in data["flavors"]:
                    fetch_json(flavor["flavor"]["url"], args.delay)
            if resource == "generation":  # 各世代的遊戲名稱
                for group in data["version_groups"]:
                    for version in fetch_json(group["url"], args.delay)["versions"]:
                        fetch_json(version["url"], args.delay)
            if i % 100 == 0:
                print(f"  {resource} {i}/{len(entries)}", flush=True)
    print(f"完成。快取位置：{CACHE}")


# ---------------------------------------------------------------- 轉換


def type_zh(ref):
    """屬性引用 → 繁中名稱。"""
    data = load(f"type/{ref_id(ref)}")
    return pick(data["names"]) if data else ""


def pokemon_zh(ref):
    """pokemon/<id> → 繁中名稱。只認 1～1025 的預設樣子，其他樣子語料沒有，回空字串。"""
    pid = ref_id(ref)
    if pid > 1025:
        return ""
    species = load(f"pokemon-species/{pid}")
    return pick(species["names"]) if species else ""


@functools.lru_cache(maxsize=None)
def learners():
    """
    朱／紫裡每個招式能被誰學會：{招式代號: {"level-up": {編號: 等級}, "egg": {編號}}}。
    讀的是 dex 抓的 cache/pokemon/，所以 kb.yaml 讓 battle 的 fetch 排在 dex 之後。
    """
    index = {}
    for path in (CACHE / "pokemon").glob("*.json"):
        pid = int(path.stem)
        if pid > 1025:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for m in data["moves"]:
            for d in m["version_group_details"]:
                if d["version_group"]["name"] != LEARN_GAME:
                    continue
                entry = index.setdefault(m["move"]["name"], {"level-up": {}, "egg": set()})
                method = d["move_learn_method"]["name"]
                if method == "level-up":
                    old = entry["level-up"].get(pid)
                    entry["level-up"][pid] = d["level_learned_at"] if old is None else min(old, d["level_learned_at"])
                elif method == "egg":
                    entry["egg"].add(pid)
    return index


def learner_lines(name, move):
    """招式 → 「升級可以學會」「遺傳可以學會」兩句；太長只列前 LEARNER_LIMIT 隻並寫總數。"""
    entry = learners().get(move)
    if not entry:
        return []

    def listing(items):
        shown = "、".join(items[:LEARNER_LIMIT])
        return shown + (f"等，共 {len(items)} 隻" if len(items) > LEARNER_LIMIT else "")

    level = [
        f"{species_zh(pid)}（{'進化時' if lv == 0 else f'等級 {lv}'}）"
        for pid, lv in sorted(entry["level-up"].items())
        if species_zh(pid)
    ]
    egg = [species_zh(pid) for pid in sorted(entry["egg"]) if species_zh(pid)]
    lines = []
    if level:
        lines.append(f"在《朱／紫》中，升級可以學會{name}的寶可夢：{listing(level)}。")
    if egg:
        lines.append(f"在《朱／紫》中，可以透過遺傳學會{name}的寶可夢：{listing(egg)}。")
    return lines


@functools.lru_cache(maxsize=None)
def berries():
    """道具代號 → 樹果資料（自然之恩、口味、硬度）。"""
    folder = CACHE / "berry"
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*.json")] if folder.is_dir() else []
    return {b["item"]["name"]: b for b in rows}


def ref_zh(kind, ref):
    """任何引用 → 繁中名稱，快取沒有回空字串。"""
    data = load(f"{kind}/{ref_id(ref)}")
    return pick(data["names"]) if data else ""


def games_of(groups):
    """version-group 引用清單 → 遊戲的繁中名稱（沒有繁中的略過，例如日版、外傳）。"""
    names = []
    for group in groups:
        data = load(f"version-group/{ref_id(group)}")
        for version in (data or {}).get("versions", []):
            name = ref_zh("version", version)
            # 加書名號：遊戲名常和寶可夢同名（皮卡丘）或只有一個字（紅、X），不加分不出是遊戲
            name = f"《{name}》" if name else ""
            if name and name not in names:
                names.append(name)
    return names


def header(name_zh, data, label):
    """每份文件的開頭：標題與「類型：…」。"""
    name_en = pick(data["names"], langs=("en",)) or data["name"]
    return [f"# {name_zh}（{name_en}）", "", f"類型：{label}"]


def join(names):
    return "、".join(names)


def battle_effects(data):
    """stat_changes 與 meta 的數值 → 句子片段，例如「自己的攻擊提高 2 階」。"""
    meta = data.get("meta") or {}
    category = (meta.get("category") or {}).get("name", "")
    target = (data.get("target") or {}).get("name", "")

    # damage-raise：傷害後改變「自己」的能力（含蠻力這種降低自己的）
    # damage-lower：傷害後改變「對手」的能力；變化招式依目標判斷
    self_side = category == "damage-raise" or (category != "damage-lower" and target in SELF_TARGETS)
    who = "自己" if self_side else "對手"
    stat_effects = []
    for change in data.get("stat_changes") or []:
        stat = STAT_ZH.get(change["stat"]["name"])
        if stat:
            verb = "提高" if change["change"] > 0 else "降低"
            stat_effects.append(f"{who}的{stat}{verb} {abs(change['change'])} 階")
    chance = meta.get("stat_chance")
    if chance and chance < 100:  # 100% 代表一定發生，不寫機率
        stat_effects = [f"{chance}% 機率使{e}" for e in stat_effects]
    effects = stat_effects

    ailment = AILMENT_ZH.get((meta.get("ailment") or {}).get("name", ""))
    if ailment:
        chance = meta.get("ailment_chance")
        effects.append(f"{chance}% 機率使對手{ailment}" if chance and chance < 100 else f"使對手{ailment}")
    if meta.get("flinch_chance"):
        chance = meta["flinch_chance"]
        effects.append(f"{chance}% 機率使對手畏縮" if chance < 100 else "使對手畏縮")
    if meta.get("crit_rate"):
        effects.append(f"容易擊中要害（要害等級 +{meta['crit_rate']}）")
    if meta.get("drain", 0) > 0:
        effects.append(f"回復造成傷害的 {meta['drain']}% HP")
    elif meta.get("drain", 0) < 0:
        effects.append(f"自己受到造成傷害 {-meta['drain']}% 的反作用力傷害")
    if meta.get("healing", 0) > 0:
        effects.append(f"回復自己最大 HP 的 {meta['healing']}%")
    if meta.get("min_hits") and meta.get("max_hits"):
        hits = meta["min_hits"] if meta["min_hits"] == meta["max_hits"] else f"{meta['min_hits']}～{meta['max_hits']}"
        effects.append(f"連續攻擊 {hits} 次")
    return effects


def build_move(data):
    """招式 → 文件行；沒有繁中名稱回 None。"""
    name = pick(data["names"])
    if not name:
        return None
    lines = header(name, data, "招式")

    type_name = type_zh(data["type"]) if data.get("type") else ""
    dc = load(f"move-damage-class/{ref_id(data['damage_class'])}") if data.get("damage_class") else None
    dc_name = pick(dc["names"]) if dc else ""
    kind = (f"{type_name}屬性的" if type_name else "") + (f"{dc_name}招式" if dc_name else "招式")
    stats = [
        f"{k} {data[f]}" for k, f in (("威力", "power"), ("命中", "accuracy"), ("PP", "pp")) if data.get(f) is not None
    ]
    lines.append(f"{name}是{kind}" + (f"，{'，'.join(stats)}" if stats else "") + "。")

    priority = data.get("priority") or 0
    if priority:
        when = "先" if priority > 0 else "晚"
        lines.append(f"{name}的優先度是 {priority:+d}，會比一般招式{when}出手。")

    effects = battle_effects(data)
    if effects:
        effects = [("有 " + e if e[0].isdigit() else e) for e in effects]  # 「10% 機率…」補成完整句子
        lines.append(f"使用{name}後，{'，'.join(effects)}。")

    target = TARGET_ZH.get((data.get("target") or {}).get("name"))
    if target:
        lines.append(f"{name}的作用對象：{target}。")
    if data.get("generation", {}).get("name") in GEN_ZH:
        lines.append(f"{name}在{GEN_ZH[data['generation']['name']]}登場。")
    flavor = latest_flavor(data.get("flavor_text_entries"))
    if flavor:
        lines.append(f"說明：{flavor}")
    lines += learner_lines(name, data["name"])  # 名單可能很長，放最後，前面的重點才會在同一個區塊
    return lines


def build_ability(data):
    """特性 → 文件行；一般特性與隱藏特性分開寫，避免小模型把兩份名單搞混。"""
    name = pick(data["names"])
    if not name or not data.get("is_main_series", True):
        return None
    lines = header(name, data, "特性")
    flavor = latest_flavor(data.get("flavor_text_entries"))
    if flavor:
        lines.append(f"說明：{name}的效果是{flavor}")
    if data.get("generation", {}).get("name") in GEN_ZH:
        lines.append(f"{name}在{GEN_ZH[data['generation']['name']]}登場。")
    # 同一隻可能因多種樣子重複出現，用 dict 去重並保持順序
    normal = dict.fromkeys(
        n for p in data.get("pokemon", []) if not p["is_hidden"] for n in [pokemon_zh(p["pokemon"])] if n
    )
    hidden = dict.fromkeys(
        n for p in data.get("pokemon", []) if p["is_hidden"] for n in [pokemon_zh(p["pokemon"])] if n
    )
    if normal:
        lines.append(f"一般特性是{name}的寶可夢：{join(normal)}。")
    if hidden:
        lines.append(f"隱藏特性是{name}的寶可夢：{join(hidden)}。")
    if normal and not hidden:
        lines.append(f"沒有寶可夢的隱藏特性是{name}。")
    return lines


def build_item(data):
    """道具 → 文件行；招式學習器不寫說明（不同遊戲對應不同招式，會誤導）。"""
    name = pick(data["names"])
    if not name:
        return None
    lines = header(name, data, "道具")
    if data.get("category"):
        cat = load(f"item-category/{ref_id(data['category'])}")
        if cat and pick(cat["names"]):
            lines.append(f"{name}的分類是{pick(cat['names'])}。")
    is_machine = data.get("category", {}).get("name") == "all-machines"
    flavor = "" if is_machine else latest_flavor(data.get("flavor_text_entries"), "text")
    if flavor:
        lines.append(f"說明：{name}的效果是{flavor}")
    attrs = [ATTRIBUTE_ZH[a["name"]] for a in data.get("attributes", []) if a["name"] in ATTRIBUTE_ZH]
    if attrs:
        lines.append(f"{name}{'，'.join(attrs)}。")
    if data.get("fling_power"):
        effect = FLING_ZH.get((data.get("fling_effect") or {}).get("name"))
        lines.append(
            f"用投擲丟出{name}時，威力是 {data['fling_power']}" + (f"，並且會{effect}" if effect else "") + "。"
        )
    berry = berries().get(data["name"])
    if berry:
        gift = type_zh(berry["natural_gift_type"]) if berry.get("natural_gift_type") else ""
        if gift and berry.get("natural_gift_power"):
            lines.append(f"{name}的自然之恩：{gift}屬性，威力 {berry['natural_gift_power']}。")
        tastes = [
            f"{ref_zh('berry-flavor', f['flavor'])} {f['potency']}"
            for f in berry["flavors"]
            if f["potency"] and ref_zh("berry-flavor", f["flavor"])
        ]
        if tastes:
            lines.append(f"{name}的口味：{'、'.join(tastes)}。")
        firmness = ref_zh("berry-firmness", berry["firmness"]) if berry.get("firmness") else ""
        if firmness:
            lines.append(f"{name}的硬度：{firmness}。")
    holders = dict.fromkeys(n for h in data.get("held_by_pokemon", []) for n in [pokemon_zh(h["pokemon"])] if n)
    if holders:
        lines.append(f"野生時可能攜帶{name}的寶可夢：{join(holders)}。")
    return lines


def build_type(data):
    """屬性 → 文件行；分「X 屬性的招式」（攻擊）與「X 屬性的寶可夢」（防守）兩種主詞。"""
    zh = pick(data["names"])
    if not zh or data["id"] not in TYPE_IDS:
        return None
    name = f"{zh}屬性"
    rel = {key: [type_zh(r) for r in data["damage_relations"].get(key, []) if type_zh(r)] for key in RELATION_KEYS}
    lines = header(name, data, "屬性")
    lines += [
        f"{name}的招式攻擊{join(rel['double_damage_to'])}屬性時效果絕佳（傷害 2 倍）。"
        if rel["double_damage_to"]
        else f"{name}的招式沒有效果絕佳的對象。",
        f"{name}的招式攻擊{join(rel['half_damage_to'])}屬性時效果不好（傷害減半）。"
        if rel["half_damage_to"]
        else f"{name}的招式沒有效果不好的對象。",
        f"{name}的招式對{join(rel['no_damage_to'])}屬性沒有效果。"
        if rel["no_damage_to"]
        else f"{name}的招式對所有屬性都有效果。",
        f"{name}的寶可夢的弱點是{join(rel['double_damage_from'])}屬性（受到的傷害 2 倍）。"
        if rel["double_damage_from"]
        else f"{name}的寶可夢沒有弱點。",
        f"{name}的寶可夢能抵抗{join(rel['half_damage_from'])}屬性（受到的傷害減半）。"
        if rel["half_damage_from"]
        else f"{name}的寶可夢沒有能抵抗的屬性。",
        f"{name}的寶可夢對{join(rel['no_damage_from'])}屬性的招式免疫。"
        if rel["no_damage_from"]
        else f"{name}的寶可夢沒有免疫的屬性。",
    ]
    return lines


def type_chart():
    """18×18 攻擊倍率：chart[攻擊屬性][防守屬性]，只列不是 1 倍的組合。"""
    chart, names = {}, {}
    for tid in TYPE_IDS:
        data = load(f"type/{tid}")
        if not data:
            continue
        names[data["name"]] = pick(data["names"])
        row = {}
        for key, mult in (("double_damage_to", 2), ("half_damage_to", 0.5), ("no_damage_to", 0)):
            for r in data["damage_relations"].get(key, []):
                row[r["name"]] = mult
        chart[data["name"]] = row
    return {
        "names": names,
        "chart": chart,
        "note": "chart[攻擊屬性][防守屬性]；沒列出的組合是 1 倍。雙屬性要把兩個倍率相乘。",
    }


def build_nature(data):
    """性格 → 文件行：提高、降低哪個能力，喜歡、討厭什麼口味。"""
    name = pick(data["names"])
    if not name:
        return None
    lines = header(name, data, "性格")
    up, down = data.get("increased_stat"), data.get("decreased_stat")
    if up and down:
        lines.append(
            f"{name}性格會讓{STAT_ZH.get(up['name'], up['name'])}提高 10%，"
            f"{STAT_ZH.get(down['name'], down['name'])}降低 10%。"
        )
    else:
        lines.append(f"{name}性格不會改變任何能力（沒有提高也沒有降低）。")
    like, hate = data.get("likes_flavor"), data.get("hates_flavor")
    if like and hate and ref_zh("berry-flavor", like) and ref_zh("berry-flavor", hate):
        lines.append(
            f"{name}性格的寶可夢喜歡{ref_zh('berry-flavor', like)}味的樹果，"
            f"討厭{ref_zh('berry-flavor', hate)}味的樹果。"
        )
    return lines


def build_generation(data):
    """世代 → 文件行：主要地區、遊戲、新登場的寶可夢與招式數量。"""
    name = pick(data["names"])
    if not name:
        return None
    lines = header(name, data, "世代")
    region = ref_zh("region", data["main_region"]) if data.get("main_region") else ""
    if region:
        lines.append(f"{name}的主要地區是{region}地區。")
    games = games_of(data.get("version_groups", []))
    if games:
        lines.append(f"{name}的遊戲：{'、'.join(games)}。")
        # 遊戲名常只有一個字（朱、紫、X），逐一寫成以遊戲名開頭的句子才檢索得到
        lines += [f"{game}是{name}的遊戲。" for game in games]
    lines.append(
        f"{name}新登場的寶可夢有 {len(data['pokemon_species'])} 隻，"
        f"新登場的招式有 {len(data['moves'])} 個"
        + (f"，新登場的特性有 {len(data['abilities'])} 個" if data.get("abilities") else "")
        + "。"
    )
    new_types = [type_zh(t) for t in data.get("types", []) if type_zh(t)]
    if new_types:
        lines.append(f"{name}新登場的屬性：{'、'.join(new_types)}。")
    return lines


def build_region(data):
    """地區 → 文件行：首次登場的世代、以這個地區為舞台的遊戲。"""
    zh_name = pick(data["names"])
    if not zh_name:
        return None
    name = f"{zh_name}地區"
    lines = header(name, data, "地區")
    gen = ref_zh("generation", data["main_generation"]) if data.get("main_generation") else ""
    if gen:
        lines.append(f"{name}在{gen}首次登場。")
    games = games_of(data.get("version_groups", []))
    if games:
        lines.append(f"以{name}為舞台的遊戲：{'、'.join(games)}。")
    return lines


BUILDERS = {
    "move": build_move,
    "ability": build_ability,
    "item": build_item,
    "type": build_type,
    "nature": build_nature,
    "generation": build_generation,
    "region": build_region,
}


def cmd_build(args):
    """清掉舊產出，逐筆轉換；有 type 時另外輸出 type-chart.json。"""
    out = ROOT / args.output
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):  # 避免已刪除的項目殘留
        old.unlink()

    for resource in args.resources:
        if resource not in BUILDERS:  # berry：只補充到道具文件
            continue
        folder = CACHE / resource
        written = skipped = 0
        for path in sorted(folder.glob("*.json"), key=lambda p: int(p.stem)) if folder.is_dir() else []:
            data = json.loads(path.read_text(encoding="utf-8"))
            lines = BUILDERS[resource](data)
            if not lines:
                skipped += 1
                continue
            (out / f"{resource}-{data['id']:04d}-{data['name']}.md").write_text(
                "\n".join(lines) + "\n", encoding="utf-8"
            )
            written += 1
        print(f"{LABEL[resource]}：產出 {written} 筆，略過 {skipped} 筆（沒有繁中名稱或不適用）")

    if "type" in args.resources:
        chart_path = out.parent / "type-chart.json"  # 放在語料資料夾旁邊，不會被當成語料凍結
        chart_path.write_text(json.dumps(type_chart(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"屬性相剋表：{chart_path}")
    print(f"語料：{out}")


def main():
    ap = argparse.ArgumentParser(description="PokéAPI 招式／特性／道具／屬性 → 中文語料")
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("fetch", "build"):
        p = sub.add_parser(name)
        p.add_argument(
            "--resources",
            default=",".join(RESOURCES),
            type=lambda s: [r for r in s.split(",") if r],
            help=f"逗號分隔，可用：{','.join(RESOURCES)}（預設全部）",
        )
        if name == "fetch":
            p.add_argument("--delay", type=float, default=0.3, help="每個請求後暫停幾秒")
        else:
            p.add_argument("--output", default="build/battle", help="語料資料夾（相對 rag/pokemon/）")
    args = ap.parse_args()
    bad = [r for r in args.resources if r not in RESOURCES]
    if bad:
        ap.error(f"不認得的種類：{'、'.join(bad)}")
    {"fetch": cmd_fetch, "build": cmd_build}[args.command](args)


if __name__ == "__main__":
    main()
