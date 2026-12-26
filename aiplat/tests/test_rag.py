"""rag：kb.yaml、版本狀態、語料檢查、模型的知識庫清單。"""

from dataclasses import replace
from pathlib import Path

import pytest

from aiplat.config import AipError
from aiplat.rag import corpus, versions
from aiplat.rag.config import Gate, KnowledgeBase, Source, load_kb
from aiplat.rag.indexing import dedupe
from aiplat.rag.models import is_ours, swap_knowledge


def make_source(tmp_path: Path, **kw) -> Source:
    base = {
        "name": "dex",
        "desc": "",
        "fetch_cmd": None,
        "build_cmd": ("true",),
        "output": "build/dex",
        "min_files": 1,
        "require": (),
        "forbid": (),
        "kb_dir": tmp_path,
    }
    return Source(**{**base, **kw})


def make_kb(tmp_path: Path) -> KnowledgeBase:
    return KnowledgeBase(
        name="pokemon",
        title="寶可夢",
        description="d",
        model="1",
        schedule=None,
        sources={},
        eval_cmd="x {model} {summary} {version}",
        gate=Gate(0.75, 0.03, ()),
        root=tmp_path,
    )


def test_real_kb_file_is_valid(repo):
    kb = load_kb(repo / "rag", "pokemon")
    assert set(kb.sources) == {"dex", "battle", "forms", "learnset", "summary"}
    assert kb.staging_model == "1-staging"
    assert kb.sources["forms"].fetch_cmd is None


def test_unknown_kb(repo):
    with pytest.raises(AipError, match="pokemon"):
        load_kb(repo / "rag", "nope")


@pytest.mark.parametrize(
    ("record", "ready"),
    [
        ({"knowledge_id": "k", "status": "ready"}, True),
        ({"knowledge_id": "k", "file_count": 10}, True),  # 舊紀錄：沒有 status，有 file_count 就算完成
        ({"knowledge_id": "k"}, False),
        ({"knowledge_id": "k", "status": "indexing"}, False),
        ({"knowledge_id": "k", "status": "deleted", "file_count": 10}, False),
        ({"status": "ready"}, False),
    ],
)
def test_is_ready(record, ready):
    assert versions.is_ready(record) is ready


def snapshot_with(tmp_path: Path, files: dict[str, bytes]) -> Path:
    for rel, content in files.items():
        path = tmp_path / "snap" / "files" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return tmp_path / "snap"


def test_validate_passes(tmp_path):
    snap = snapshot_with(tmp_path, {"a.md": "# 皮卡丘（電鼠，全國編號 #25）\n屬性：電\n".encode()})
    source = make_source(tmp_path, require=(r"^# .+（.+）$",), forbid=(r"屬性：[A-Za-z]+",))
    assert corpus.validate(source, snap) == (1, [])


def test_validate_reports_each_rule(tmp_path):
    snap = snapshot_with(tmp_path, {"a.md": "沒有標題\n屬性：Electric\n".encode(), "b.md": b"\xff\xfe"})
    source = make_source(tmp_path, min_files=5, require=(r"^# ",), forbid=(r"屬性：[A-Za-z]+",))
    count, problems = corpus.validate(source, snap)
    text = "\n".join(problems)
    assert count == 2
    assert "少於 min_files 5" in text
    assert "不是 UTF-8" in text and "b.md" in text
    assert "缺少 /^# /" in text
    assert "屬性：Electric" in text


def test_swap_knowledge_keeps_position_and_others(tmp_path):
    kb = make_kb(tmp_path)
    record = {"knowledge_id": "new", "knowledge_name": "寶可夢 @v2"}
    other = {"id": "o", "name": "其他", "type": "collection"}
    old = {"id": "old", "name": "寶可夢 @v1", "type": "collection"}
    manual = {"id": "m", "name": "寶可夢", "type": "collection"}
    result = swap_knowledge([other, old, manual], kb, record)
    assert [item["id"] for item in result] == ["o", "new"]
    assert swap_knowledge(None, kb, record)[0]["id"] == "new"


def test_is_ours(tmp_path):
    kb = make_kb(tmp_path)
    assert is_ours({"name": "寶可夢 @abc", "type": "collection"}, kb)
    assert not is_ours({"name": "寶可夢大全", "type": "collection"}, kb)
    assert not is_ours({"name": "寶可夢 @abc", "type": "file"}, kb)


def test_dedupe_keeps_first(tmp_path):
    entries = [("a", tmp_path / "a.md", "h1"), ("b", tmp_path / "b.md", "h2"), ("c", tmp_path / "c.md", "h1")]
    kept, skipped = dedupe(entries)
    assert [k for k, _, _ in kept] == ["a", "b"]
    assert skipped == {"c.md": "a.md"}


def test_source_paths(tmp_path):
    source = replace(make_source(tmp_path), name="battle")
    assert source.output_dir == tmp_path / "build" / "dex"
    assert source.data_dir == tmp_path / "data" / "sources" / "battle"
