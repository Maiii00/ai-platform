"""dataset：分層抽樣、資料集 hash、從 CSV 建立有版本的資料集。"""

import csv
import json

import pytest

from aiplat import dataset


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "category", "request", "en_prompt", "status", "format"])
        writer.writeheader()
        writer.writerows(rows)


def sample_rows(n=30):
    rows = []
    for i in range(1, n + 1):
        fmt, cat = ("detailed", "scene") if i % 5 == 0 else ("tags", "icon")
        rows.append(
            {
                "id": i,
                "category": cat,
                "request": f"需求 {i}",
                "en_prompt": f"prompt {i}, tag",
                "status": "ok",
                "format": fmt,
            }
        )
    return rows


def test_stratified_split_covers_every_stratum():
    rows = list(range(20))
    formats = ["a"] * 16 + ["b"] * 4
    eval_rows, train_rows, counts = dataset.stratified_split(rows, formats, 5)
    assert len(eval_rows) == 5 and len(train_rows) == 15
    assert set(eval_rows).isdisjoint(train_rows)
    assert counts.get("b", 0) >= 1


def test_stratified_split_zero_and_length_mismatch():
    assert dataset.stratified_split([1, 2], ["a", "a"], 0) == ([], [1, 2], {})
    with pytest.raises(ValueError):
        dataset.stratified_split([1, 2, 3], ["a", "b"], 1)


def test_dataset_hash_ignores_order():
    a, b = {"messages": [1]}, {"messages": [2]}
    assert dataset._dataset_hash([a, b], [b]) == dataset._dataset_hash([b, a], [b])
    assert dataset._dataset_hash([a], [b]) != dataset._dataset_hash([b], [a])


def test_build_messages_unknown_format():
    assert dataset.build_messages("需求", "prompt", "weird") is None
    record = dataset.build_messages("需求", "prompt, tag", "tags", "icon", with_type=True)
    user, assistant = record["messages"][-2:]
    assert "Type: icon" in user["content"] and assistant["content"] == "prompt, tag"


def test_build_end_to_end(tmp_path):
    rows = sample_rows()
    rows.append({"id": 99, "category": "icon", "request": "x", "en_prompt": "y", "status": "draft", "format": "tags"})
    rows.append({"id": 100, "category": "icon", "request": "", "en_prompt": "y", "status": "ok", "format": "tags"})
    csv_path = tmp_path / "prompts.csv"
    write_csv(csv_path, rows)

    first = dataset.build(csv_path, tmp_path, eval_size=6, seed=1)
    assert first.created
    assert first.manifest["counts"] == {"train": 24, "eval": 6, "skipped": 2}
    assert (tmp_path / "eval.jsonl").is_file()
    assert dataset.resolve(tmp_path) == (first.hash, first.path)

    # 同樣的輸入：沿用同一版
    again = dataset.build(csv_path, tmp_path, eval_size=6, seed=1)
    assert again.hash == first.hash and not again.created

    # 新增資料：驗證集凍結不變，新資料進訓練集
    write_csv(
        csv_path,
        [
            *rows,
            {
                "id": 31,
                "category": "icon",
                "request": "新的",
                "en_prompt": "new, tag",
                "status": "ok",
                "format": "tags",
            },
        ],
    )
    grown = dataset.build(csv_path, tmp_path, eval_size=6, seed=1)
    assert grown.hash != first.hash
    assert grown.manifest["counts"]["train"] == 25 and grown.manifest["counts"]["eval"] == 6
    frozen = (tmp_path / "eval.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in frozen] == [
        json.loads(line) for line in (first.path / "eval.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def test_build_without_usable_rows(tmp_path):
    csv_path = tmp_path / "prompts.csv"
    write_csv(
        csv_path, [{"id": 1, "category": "", "request": "x", "en_prompt": "y", "status": "draft", "format": "tags"}]
    )
    with pytest.raises(ValueError, match="status=ok"):
        dataset.build(csv_path, tmp_path, eval_size=1)


def test_resolve_missing(tmp_path):
    with pytest.raises(FileNotFoundError, match="preprocess"):
        dataset.resolve(tmp_path)
