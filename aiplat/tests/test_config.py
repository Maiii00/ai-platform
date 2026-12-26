"""config：讀訓練任務 yaml。"""

from pathlib import Path

import pytest
import yaml

from aiplat.config import AipError, load_task

BASE = {
    "base_model": "unsloth/gemma-3-4b-it",
    "ollama_model": "gemma3-test",
    "data": {"source": "prompts.csv", "eval_size": 10},
    "smoke_test": {"request": "畫一隻橘貓"},
    "train": {
        "epochs": 2,
        "learning_rate": "2e-4",
        "batch_size": 2,
        "grad_accum": 8,
        "max_seq_length": 320,
        "lora_r": 8,
        "lora_alpha": 16,
    },
}


def write_task(root: Path, name: str, data: dict) -> Path:
    (root / "tasks").mkdir(exist_ok=True)
    (root / "tasks" / f"{name}.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return root


def test_real_task_file_is_valid(repo):
    task = load_task(repo / "training", "sdxl-prompt")
    assert task.ollama_model == "gemma3-sdxl"
    assert isinstance(task.train.learning_rate, float)


def test_yaml_scientific_notation_becomes_float(tmp_path):
    # PyYAML 把 2e-4 讀成字串，_coerce 要轉回 float
    assert yaml.safe_load("x: 2e-4")["x"] == "2e-4"
    task = load_task(write_task(tmp_path, "t", BASE), "t")
    assert task.train.learning_rate == pytest.approx(2e-4)
    assert isinstance(task.train.batch_size, int)


def test_defaults(tmp_path):
    task = load_task(write_task(tmp_path, "t", BASE), "t")
    assert task.train.gguf_quant == "Q8_0"
    assert task.smoke_format == "tags"
    assert task.sweep == ({},)


def test_missing_train_fields_listed_together(tmp_path):
    data = {**BASE, "train": {"epochs": 1}}
    with pytest.raises(AipError) as exc:
        load_task(write_task(tmp_path, "t", data), "t")
    for field in ("learning_rate", "batch_size", "lora_alpha"):
        assert field in str(exc.value)


def test_unknown_train_field(tmp_path):
    data = {**BASE, "train": {**BASE["train"], "typo_field": 1}}
    with pytest.raises(AipError, match="不認得的欄位"):
        load_task(write_task(tmp_path, "t", data), "t")


def test_missing_required_setting(tmp_path):
    data = {k: v for k, v in BASE.items() if k != "ollama_model"}
    with pytest.raises(AipError, match="ollama_model"):
        load_task(write_task(tmp_path, "t", data), "t")


def test_unknown_task_lists_available(tmp_path):
    write_task(tmp_path, "alpha", BASE)
    with pytest.raises(AipError, match="alpha"):
        load_task(tmp_path, "nope")


def test_sweep_overrides_and_coerces(tmp_path):
    data = {**BASE, "sweep": [{}, {"lora_r": "16", "learning_rate": "1e-4"}]}
    task = load_task(write_task(tmp_path, "t", data), "t")
    assert task.train_params(0).lora_r == 8
    p = task.train_params(1)
    assert p.lora_r == 16 and p.learning_rate == pytest.approx(1e-4)


def test_sweep_index_out_of_range(tmp_path):
    task = load_task(write_task(tmp_path, "t", BASE), "t")
    with pytest.raises(AipError, match="sweep 只有 1 組"):
        task.train_params(1)
