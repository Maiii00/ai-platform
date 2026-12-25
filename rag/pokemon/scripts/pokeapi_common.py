"""
PokéAPI 腳本共用的常數、抓取與讀取函式。

fetch-pokemon.py、to-corpus.py、pokeapi-resources.py 都放在 scripts/，
用 python3 scripts/<腳本>.py 執行時，這個檔案會在搜尋路徑上，直接 import 即可。
"""

import functools
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://pokeapi.co/api/v2"
CACHE = Path(__file__).resolve().parent.parent / "cache"
UA = "ai-platform-rag-study/1.0 (internal research)"

TYPE_IDS = range(1, 19)  # 18 個正式屬性；19 以後是星晶、unknown 等，沒有相剋關係
# 繁中說明一定有中文字；沒有的是 N/A、ーーー 這類佔位文字
HAN = re.compile(r"[一-鿿]")
STAT_ZH = {
    "hp": "HP",
    "attack": "攻擊",
    "defense": "防禦",
    "special-attack": "特攻",
    "special-defense": "特防",
    "speed": "速度",
    "accuracy": "命中率",
    "evasion": "閃避率",
}
# PokéAPI 只有 10 種顏色，直接對照，不用另外抓 pokemon-color
COLOR_ZH = {
    "black": "黑色",
    "blue": "藍色",
    "brown": "褐色",
    "gray": "灰色",
    "green": "綠色",
    "pink": "粉紅色",
    "purple": "紫色",
    "red": "紅色",
    "white": "白色",
    "yellow": "黃色",
}
GEN_ZH = {
    "generation-i": "第一世代",
    "generation-ii": "第二世代",
    "generation-iii": "第三世代",
    "generation-iv": "第四世代",
    "generation-v": "第五世代",
    "generation-vi": "第六世代",
    "generation-vii": "第七世代",
    "generation-viii": "第八世代",
    "generation-ix": "第九世代",
}
# 蛋群：名稱和 PokéAPI 的繁中一致，快取沒有 egg-group 時才用這張表
EGG_GROUP_ZH = {
    "monster": "怪獸",
    "water1": "水中1",
    "bug": "蟲",
    "flying": "飛行",
    "ground": "陸上",
    "fairy": "妖精",
    "plant": "植物",
    "humanshape": "人型",
    "water3": "水中3",
    "mineral": "礦物",
    "indeterminate": "不定形",
    "water2": "水中2",
    "ditto": "百變怪",
    "dragon": "龍",
    "no-eggs": "未發現",
}
# 成長速度：PokéAPI 沒有繁中名稱。附上升到 100 級需要的總經驗值，用詞不同也不會誤會
GROWTH_ZH = {
    "slow-then-very-fast": ("最快", 600000),
    "fast": ("快", 800000),
    "medium": ("較快", 1000000),
    "medium-slow": ("較慢", 1059860),
    "slow": ("慢", 1250000),
    "fast-then-very-slow": ("最慢", 1640000),
}
NAMES_PER_LINE = 40  # 名單每行最多幾個名稱，超過就拆行
# 型態只收超級進化與地區型態；極巨化的屬性、特性、種族值都和原本一樣，收了只會多出重複內容
FORM_KEEP = ("-mega", "-alola", "-galar", "-hisui", "-paldea")


# ---------------------------------------------------------------- 抓取


def cache_path(url):
    """API 網址 → 快取檔路徑，例如 .../pokemon/25/ → cache/pokemon/25.json。"""
    rel = url.split("/api/v2/", 1)[1].strip("/")
    return CACHE / f"{rel}.json"


def fetch_json(url, delay, retries=3):
    """有快取就讀快取；沒有才送出請求，失敗時指數退避重試。"""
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
            wait = delay * (4**attempt)  # 0.3 → 1.2 → 4.8 秒
            print(f"\n  ! {url} 失敗（{err}），{wait:.1f} 秒後重試", file=sys.stderr)
            time.sleep(wait)
    else:
        raise RuntimeError(f"重試 {retries} 次仍失敗：{url}")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    time.sleep(delay)  # 只有真的送出請求才等
    return data


# ---------------------------------------------------------------- 讀取


@functools.lru_cache(maxsize=None)
def load(rel):
    """讀快取，例如 load("type/13")；沒有就回 None。同一個檔案只讀一次，呼叫端不可修改回傳值。"""
    path = CACHE / f"{rel}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def ref_id(ref):
    """PokéAPI 引用 {"url": ".../type/13/"} → 13。"""
    return int(ref["url"].rstrip("/").rsplit("/", 1)[-1])


def clean(text):
    """去掉遊戲文字裡的換行與換頁字元。"""
    return text.replace("\n", "").replace("\x0c", "")


def pick(entries, field="name", langs=("zh-hant",), strip=True):
    """從多語言清單依 langs 的順序取第一個找到的語言，都沒有就回空字串。"""
    for lang in langs:
        for e in entries or []:
            if e.get("language", {}).get("name") == lang:
                text = clean(e[field])
                return text.strip() if strip else text
    return ""


def is_kept_form(name):
    """pokemon 代號是不是要收的型態（排除霸主寶可夢、皮卡丘帽子這類外觀變化）。"""
    return any(k in name for k in FORM_KEEP) and "totem" not in name and "-cap" not in name


def species_zh(pid):
    """全國編號 → 繁中名稱，快取沒有回空字串。"""
    species = load(f"pokemon-species/{pid}")
    return pick(species["names"]) if species else ""


def name_lines(head, names, size=NAMES_PER_LINE):
    """
    名單 → 文件行。太長就拆成好幾行，每行都重複開頭，
    Open WebUI 切塊後每一塊仍知道這份名單在講什麼。
    """
    if not names:
        return []
    if len(names) <= size:
        return [f"{head}：{'、'.join(names)}。"]
    parts = [names[i : i + size] for i in range(0, len(names), size)]
    return [f"{head}（{n}/{len(parts)}）：{'、'.join(p)}。" for n, p in enumerate(parts, 1)]


def latest_flavor(entries, field="flavor_text"):
    """最新一版「有中文字」的繁中說明（清單依版本排序，最後一筆最新）。道具的欄位叫 text。"""
    texts = [clean(e[field]).strip() for e in entries or [] if e.get("language", {}).get("name") == "zh-hant"]
    texts = [t for t in texts if HAN.search(t)]
    return texts[-1] if texts else ""
