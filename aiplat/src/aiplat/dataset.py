"""
把prompts.csv 轉成訓練用 JSONL，產生一個資料集：
data/<任務>/datasets/<hash>/{train,eval}.jsonl + manifest.json。

datasets/current 記著最近一次預處理產出的 hash
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

__all__ = ["RECIPE_VERSION", "BuildResult", "build", "resolve"]

# 預處理邏輯的版本。改變輸出形狀時要 +1
RECIPE_VERSION = "1"

# ============================================================
# 指令包裝
# ============================================================
# tags：短標籤，圖片提示詞生成用。
# detailed：長描述，含分層構圖與輸出需求，給需要完整提示詞的場合用。
# 需求本身中英文都可以，模型兩種輸入都要能處理
#
# 索引 0 是原始措辭，variants="off" 會固定用它，確保能和舊模型對照。
INSTRUCTIONS = {
    "tags": [
        "Convert the user's image request into one English SDXL prompt.\n"
        "Output only comma-separated English tags, lowercase, on a single line.",

        "Turn the request below into an English SDXL prompt.\n"
        "Reply with a single line of lowercase English tags separated by commas, "
        "nothing else.",

        "Write an English SDXL prompt for the request below.\n"
        "Return comma-separated lowercase tags only, on one line, with no sentences.",
    ],
    "detailed": [
        "Convert the user's image request into a detailed English image prompt.\n"
        "Describe the subject, composition layers, color palette, lighting and mood, "
        "then state the output requirements and what must not appear.",

        "Turn the request below into a detailed English image prompt.\n"
        "Write out the subject, how the composition is layered, the palette, the "
        "lighting and the mood, and finish with the output size and anything that "
        "must be excluded.",

        "Write a detailed English image prompt for the request below.\n"
        "Cover the subject, the depth layers, the colour palette, the lighting and "
        "the mood in full sentences, then give the output requirements and what "
        "must not appear.",
    ],
}

# JSON 協定：Open WebUI 前端解析失敗時會改用原始訊息
# 索引與 INSTRUCTIONS 對齊，措辭 0 刻意貼近 Open WebUI 的預設用語。
JSON_INSTRUCTIONS = [
    'Strictly return in JSON format: {"prompt": "..."}',
    'Return the result as JSON: {"prompt": "..."}',
    'Reply with JSON only, in the form {"prompt": "..."}',
]

VARIANT_COUNT = 3


# ---------------------------------------------------------------- 包裝


def pick_variant(row_id: int) -> tuple[int, bool, bool]:
    """
    依資料列 id 決定這筆資料用哪一種指令包裝。

    Args:
        row_id: CSV 的 id 欄位

    Returns:
        (措辭索引 0–2, 要不要加 Type 行, 要不要包成 JSON)
    """
    # 用 id 算而不是亂數，重跑結果才一致，資料集 hash 才穩定。
    # 三個維度用 %3、//3、//6 拆開，id 0–11 剛好把 12 種組合各用一次。
    phrasing = row_id % VARIANT_COUNT
    with_type = (row_id // VARIANT_COUNT) % 2 == 0
    as_json = (row_id // (VARIANT_COUNT * 2)) % 2 == 0
    return phrasing, with_type, as_json


def build_user_content(request, fmt, category, phrasing=0, with_type=False, as_json=False):
    """
    組出送給模型的 user 訊息：指令、可選的 Type 行、需求。

    Args:
        request: 使用者的繪圖需求
        fmt: "tags" 或 "detailed"
        category: 類別，with_type 為真時寫進 Type 行
        phrasing: 用第幾種措辭，0–2
        with_type: 要不要加 Type 行
        as_json: 要不要加「回 JSON」的指令

    Returns:
        組好的文字；fmt 不認得時回 None
    """
    # JSON 指令行接在格式指令後面、空行之前，和 Open WebUI 的結構一致。
    choices = INSTRUCTIONS.get((fmt or "tags").strip().lower())
    if choices is None:
        return None

    lines = [choices[phrasing % len(choices)]]
    if as_json:
        lines.append(JSON_INSTRUCTIONS[phrasing % len(JSON_INSTRUCTIONS)])
    lines.append("")
    if with_type and category:
        lines.append(f"Type: {category}")
    lines.append(f"Request: {request}")
    return "\n".join(lines)


def build_messages(request, en_prompt, fmt, category=None,
                   phrasing=0, with_type=False, as_json=False):
    """
    組出一筆訓練資料：user 提問加上 assistant 的標準答案。

    Args:
        request: 使用者的繪圖需求
        en_prompt: 標準答案的英文提示詞
        fmt: "tags" 或 "detailed"
        category: 類別，with_type 為真時寫進 Type 行
        phrasing: 用第幾種措辭，0–2
        with_type: 要不要加 Type 行
        as_json: 要不要加「回 JSON」的指令

    Returns:
        {"messages": [...]}；fmt 不認得時回 None
    """
    content = build_user_content(request, fmt, category, phrasing, with_type, as_json)
    if content is None:
        return None
    # 用 json.dumps 產生，跳脫交給標準函式庫處理
    answer = json.dumps({"prompt": en_prompt}, ensure_ascii=False) if as_json else en_prompt
    return {
        "messages": [
            {"role": "user", "content": content},
            {"role": "assistant", "content": answer},
        ]
    }


def user_content(record: dict) -> str | None:
    """
    取出一筆資料的 user 訊息，用來判斷是不是同一題。

    Args:
        record: 一筆訓練資料

    Returns:
        user 訊息的文字；沒有就回 None
    """
    for message in record["messages"]:
        if message["role"] == "user":
            return message["content"]
    return None


def load_user_contents(path: Path) -> set:
    """
    讀 eval.jsonl，收集裡面所有題目。

    Args:
        path: eval.jsonl 的路徑

    Returns:
        所有 user 訊息的集合
    """
    contents = set()
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                contents.add(user_content(json.loads(line)))
    return contents


# ---------------------------------------------------------------- 分層抽樣


def stratified_split(rows: list, formats: list, eval_count: int):
    """
    依各層比例抽出驗證集，其餘當訓練集。

    Args:
        rows: 洗牌後的所有資料
        formats: 每筆資料的分層鍵，和 rows 一一對應
        eval_count: 要抽幾筆

    Returns:
        (驗證集, 訓練集, 各層抽了幾筆)
    """
    # 每一層都要有代表，不然某一層表現變差時 eval_loss 看不出來。
    if eval_count <= 0:
        return [], rows, {}

    groups: dict = {}
    for record, fmt in zip(rows, formats):
        groups.setdefault(fmt, []).append(record)

    quota = {}
    for fmt, group in sorted(groups.items()):
        # 每一層至少抽 1 筆，避免佔比低的類別完全沒被驗證到
        quota[fmt] = max(1, round(eval_count * len(group) / len(rows)))

    picked: list = []
    chosen: set = set()
    cursor = {fmt: 0 for fmt in groups}
    while len(picked) < eval_count:
        progressed = False
        for fmt, group in sorted(groups.items()):
            index = cursor[fmt]
            if index < quota[fmt] and index < len(group):
                picked.append(group[index])
                chosen.add(id(group[index]))
                cursor[fmt] = index + 1
                progressed = True
                if len(picked) >= eval_count:
                    break
        if not progressed:
            break

    # 配額湊不滿時（某些層的資料比配額少）從剩下的補齊
    for record in rows:
        if len(picked) >= eval_count:
            break
        if id(record) not in chosen:
            picked.append(record)
            chosen.add(id(record))

    counts: dict = {}
    for record, fmt in zip(rows, formats):
        if id(record) in chosen:
            counts[fmt] = counts.get(fmt, 0) + 1

    return picked, [r for r in rows if id(r) not in chosen], counts


# ---------------------------------------------------------------- 建資料集

CURRENT = "current"


@dataclass
class BuildResult:
    hash: str
    path: Path
    created: bool          # False 代表這個 hash 已經存在，這次沒有重建
    manifest: dict = field(default_factory=dict)


def resolve(data_dir: Path, wanted: str = CURRENT) -> tuple[str, Path]:
    """
    把 "current" 或 hash 轉成實際的資料集目錄，找不到就丟 FileNotFoundError。

    Args:
        data_dir: 任務資料目錄，例如 training/data/sdxl-prompt
        wanted: "current" 或資料集 hash

    Returns:
        (hash, 資料集目錄)
    """
    root = Path(data_dir) / "datasets"
    if not wanted or wanted == CURRENT:
        # 用 current 指標而不是修改時間最新的目錄：CSV 改回舊內容時會沿用舊 hash，
        # 那個目錄的修改時間是舊的，按時間挑會挑錯。
        pointer = root / CURRENT
        if not pointer.is_file():
            raise FileNotFoundError(f"{pointer} 不存在。先跑 aip preprocess 產生資料集。")
        wanted = pointer.read_text(encoding="utf-8").strip()

    path = root / wanted
    if not (path / "manifest.json").is_file():
        available = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
        raise FileNotFoundError(
            f"找不到資料集 {wanted}。現有的：{'、'.join(available) or '（沒有）'}")
    return wanted, path


def _canonical(record: dict) -> str:
    """
    把一筆資料轉成鍵排序過的固定字串，拿來算 hash。

    Args:
        record: 一筆訓練資料

    Returns:
        JSON 字串
    """
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _dataset_hash(train_rows: list, eval_rows: list) -> str:
    """
    算出資料集的身分：邏輯版本 + 訓練集內容 + 驗證集內容。

    Args:
        train_rows: 訓練集
        eval_rows: 驗證集

    Returns:
        12 個字元的 hex 字串
    """
    # 內容先排序再 hash：同樣的資料、不同的順序會算出同一個 hash。
    digest = hashlib.sha256()
    digest.update(f"recipe={RECIPE_VERSION}\n".encode())
    for label, records in (("train", train_rows), ("eval", eval_rows)):
        digest.update(f"--{label}:{len(records)}\n".encode())
        for line in sorted(_canonical(r) for r in records):
            digest.update(line.encode("utf-8"))
            digest.update(b"\n")
    return digest.hexdigest()[:12]


def _write_jsonl(path: Path, records: list) -> None:
    """
    把資料寫成 JSONL，一行一筆，中文保持原樣。

    Args:
        path: 輸出檔案
        records: 要寫入的資料
    """
    with open(path, "w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _file_sha256(path: Path) -> str:
    """
    算檔案的 SHA-256，記進 manifest 追查來源用。

    Args:
        path: 要算的檔案

    Returns:
        hex 字串
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_rows(source_csv: Path) -> tuple[list, int]:
    """
    讀 CSV、套上指令包裝，略過不合格的資料列。

    Args:
        source_csv: 原始 CSV 的路徑

    Returns:
        ([(訓練資料, 分層鍵)], 略過的筆數)
    """
    pairs, skipped = [], 0
    with open(source_csv, newline="", encoding="utf-8-sig") as handle:
        for index, row in enumerate(csv.DictReader(handle)):
            request = (row.get("request") or "").strip()
            en = (row.get("en_prompt") or "").strip()
            if (row.get("status") or "").strip().lower() != "ok" or not request or not en:
                skipped += 1
                continue
            fmt = (row.get("format") or "tags").strip().lower()
            category = (row.get("category") or "").strip().lower()
            try:
                row_id = int(row.get("id") or index)
            except ValueError:
                row_id = index

            record = build_messages(request, en, fmt, category, *pick_variant(row_id))
            if record is None:
                # format 欄填了 tags 或 detailed 以外的值
                skipped += 1
                continue
            # 分層鍵用 format×category，佔比小的類別才不會整個沒被驗證到
            pairs.append((record, f"{fmt}/{category or 'uncat'}"))
    return pairs, skipped


def build(source_csv: Path, data_dir: Path, *, eval_size: int, seed: int = 42) -> BuildResult:
    """
    讀 CSV、產生有版本的資料集並更新 datasets/current；找不到 CSV 或沒有可用資料時丟例外。

    Args:
        source_csv: 原始 CSV 的路徑
        data_dir: 任務資料目錄
        eval_size: 第一次建立驗證集時抽幾筆
        seed: 洗牌用的亂數種子

    Returns:
        BuildResult（hash、目錄、是否新建、manifest）
    """
    # 產出：data_dir/eval.jsonl         凍結驗證集，只建一次，要重抽就刪掉它
    #       data_dir/datasets/<hash>/  這個版本
    #       data_dir/datasets/current  這次結果的 hash
    # 冪等：同樣的輸入算出同樣的 hash，目錄已存在就沿用（created=False）。
    source_csv, data_dir = Path(source_csv), Path(data_dir)
    if not source_csv.is_file():
        raise FileNotFoundError(f"找不到原始資料：{source_csv}")

    pairs, skipped = _read_rows(source_csv)
    if not pairs:
        raise ValueError(
            f"{source_csv} 沒有任何 status=ok 且 request/en_prompt 都有內容的資料列。")

    random.Random(seed).shuffle(pairs)
    rows = [record for record, _ in pairs]
    strata = [key for _, key in pairs]

    # 驗證集一旦切出來就固定：之後新增的資料一律進訓練集
    frozen_path = data_dir / "eval.jsonl"
    notes: list[str] = []
    eval_strata: dict = {}
    if frozen_path.is_file():
        frozen = load_user_contents(frozen_path)
        eval_rows = [json.loads(line) for line in
                     frozen_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        train_rows = [r for r in rows if user_content(r) not in frozen]
        missing = len(frozen) - (len(rows) - len(train_rows))
        notes.append(f"沿用既有凍結驗證集 {len(frozen)} 筆")
        if missing > 0:
            notes.append(f"注意：驗證集有 {missing} 筆在 CSV 裡找不到，可能被改過或刪掉了")
        new_frozen = False
    else:
        eval_count = min(eval_size, len(rows) - 1) if eval_size > 0 else 0
        eval_rows, train_rows, eval_strata = stratified_split(rows, strata, eval_count)
        notes.append(f"新建立凍結驗證集 {len(eval_rows)} 筆（之後不會再變動）")
        new_frozen = True

    dataset_hash = _dataset_hash(train_rows, eval_rows)
    root = data_dir / "datasets"
    out_dir = root / dataset_hash

    if (out_dir / "manifest.json").is_file():
        manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        manifest["notes"] = notes   # 顯示這次的情況，不是當初建立時的
        created = False
    else:
        manifest = {
            "hash": dataset_hash,
            "recipe_version": RECIPE_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": {"file": source_csv.name, "sha256": _file_sha256(source_csv)},
            "counts": {"train": len(train_rows), "eval": len(eval_rows), "skipped": skipped},
            "params": {"eval_size": eval_size, "seed": seed},
            "eval_strata": eval_strata,
            "notes": notes,
        }
        # 先寫到暫存目錄再改名，中途失敗不會留下半套的版本目錄
        staging = out_dir.with_name(out_dir.name + ".partial")
        if staging.is_dir():
            for leftover in staging.iterdir():
                leftover.unlink()
            staging.rmdir()
        staging.mkdir(parents=True)
        _write_jsonl(staging / "train.jsonl", train_rows)
        _write_jsonl(staging / "eval.jsonl", eval_rows)
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staging.rename(out_dir)
        created = True

    if new_frozen and eval_rows:
        _write_jsonl(frozen_path, eval_rows)
    (root / CURRENT).write_text(dataset_hash + "\n", encoding="utf-8")

    return BuildResult(hash=dataset_hash, path=out_dir, created=created, manifest=manifest)
