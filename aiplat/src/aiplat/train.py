"""
用 Unsloth 微調，訓練過程記錄到 MLflow。

訓練邏輯（視覺塔搬 CPU、gemma-3 回合標記、paged_adamw_8bit、載入時濾雜訊）
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import re
import sys
from pathlib import Path

from .config import AipError, Task, TrainParams, mlflow_uri

log = logging.getLogger(__name__)

# 訓練需要的最低可用顯存
MIN_FREE_VRAM_GB = 4.3


class _LineFilter(io.TextIOBase):
    """把符合 pattern 的整行丟掉，其餘原樣輸出"""

    def __init__(self, target, pattern):
        """
        建立過濾器。

        Args:
            target: 實際輸出的地方，通常是 sys.stdout
            pattern: 要丟掉的行的正規表示式
        """
        self.target = target
        self.pattern = re.compile(pattern)
        self._buf = ""

    def write(self, text):
        """
        收進緩衝區，每湊滿一行就判斷要不要輸出。

        Args:
            text: 要寫入的文字

        Returns:
            寫入的字元數（TextIOBase 規定要回傳）
        """
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if not self.pattern.search(line):
                self.target.write(line + "\n")
        return len(text)

    def flush(self):
        """把輸出端的緩衝送出。"""
        self.target.flush()


def check_vram() -> float:
    """
    確認有 GPU 而且可用顯存夠訓練，不夠就直接結束程式。

    Returns:
        可用顯存（GB）
    """
    import torch

    if not torch.cuda.is_available():
        sys.exit("找不到 GPU。容器要帶 --gpus all，而且主機要有 nvidia-container-toolkit。")

    free_bytes, total_bytes = torch.cuda.mem_get_info()
    free_gb = free_bytes / 1024**3
    total_gb = total_bytes / 1024**3
    log.info(f"GPU：{torch.cuda.get_device_name(0)}　可用 {free_gb:.1f} / {total_gb:.1f} GB")

    if free_gb < MIN_FREE_VRAM_GB:
        sys.exit(
            f"可用顯存只有 {free_gb:.1f} GB，低於 {MIN_FREE_VRAM_GB} GB，訓練會失敗。\n"
            "Ollama 是否還在跑？（DAG 的 stop_ollama 應該要先停掉它）"
        )
    return free_gb


def count_lines(path: Path) -> int:
    """
    數檔案裡非空白的行數。

    Args:
        path: 要數的檔案

    Returns:
        行數
    """
    with open(path, encoding="utf-8") as handle:
        return sum(1 for line in handle if line.strip())


def move_vision_tower(model, device):
    """
    把模型的視覺塔搬到指定裝置。

    Args:
        model: Unsloth 載入的模型
        device: "cpu" 或 "cuda"

    Returns:
        視覺塔的模組名稱；找不到就回 None
    """
    # 純文字訓練用不到視覺塔，搬到 CPU 可省約 850 MB 顯存；匯出 GGUF 前要搬回 GPU。
    import torch

    for name, module in model.named_modules():
        if name.endswith("vision_tower"):
            module.to(device)
            if device == "cpu":
                torch.cuda.empty_cache()
            return name
    return None


def load_jsonl_dataset(path: Path, tokenizer):
    """
    讀 JSONL，用 tokenizer 的對話模板轉成訓練用的文字。

    Args:
        path: JSONL 檔案
        tokenizer: 已套用 gemma-3 對話模板的 tokenizer

    Returns:
        多了 text 欄位的 Dataset
    """
    from datasets import load_dataset

    dataset = load_dataset("json", data_files=str(path), split="train")

    if "messages" not in dataset.column_names:
        sys.exit(f"{path} 缺少 messages 欄位，實際欄位是 {dataset.column_names}。")

    def apply_template(examples):
        """
        把一批對話套上對話模板。

        Args:
            examples: datasets 傳進來的一批資料

        Returns:
            {"text": [...]}
        """
        # 去掉開頭的 <bos>：tokenizer 之後會自己加一個，重複會影響訓練
        texts = [
            tokenizer.apply_chat_template(convo, tokenize=False, add_generation_prompt=False).removeprefix("<bos>")
            for convo in examples["messages"]
        ]
        return {"text": texts}

    return dataset.map(apply_template, batched=True)


def run(task: Task, p: TrainParams, dataset_dir: Path, run_name: str) -> None:
    """
    訓練一次，把參數、loss、GGUF 路徑記進 MLflow；失敗時丟例外。

    Args:
        task: 任務設定
        p: 這次用的超參數（已套用 sweep）
        dataset_dir: 資料集目錄
        run_name: MLflow 的 run 名稱，也是輸出子目錄的名稱
    """
    train_path = dataset_dir / "train.jsonl"
    eval_path = dataset_dir / "eval.jsonl"
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    dataset_hash = manifest["hash"]

    has_eval = eval_path.is_file()

    # unsloth 必須在 transformers 之前匯入，才能套用它的最佳化
    # isort: off
    from unsloth import FastModel
    from unsloth.chat_templates import get_chat_template, train_on_responses_only
    import mlflow
    import torch
    from trl import SFTConfig, SFTTrainer
    # isort: on

    check_vram()

    run_dir = task.output_dir / run_name
    run_dir.mkdir(parents=True, exist_ok=True)

    tracking_uri = mlflow_uri()
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(task.name)

    # MLflow
    with mlflow.start_run(run_name=run_name) as run:
        log.info(f"MLflow run：{tracking_uri}/#/experiments/{run.info.experiment_id}/runs/{run.info.run_id}")

        # tag 而不是 param：之後要用 "哪些 run 用了這份資料" 來查詢
        mlflow.set_tags(
            {
                "dataset_hash": dataset_hash,
                "recipe_version": manifest.get("recipe_version", ""),
            }
        )

        mlflow.log_params(
            {
                "base_model": task.base_model,
                "dataset_hash": dataset_hash,
                "lora_r": p.lora_r,
                "lora_alpha": p.lora_alpha,
                "learning_rate": p.learning_rate,
                "batch_size": p.batch_size,
                "grad_accum": p.grad_accum,
                "effective_batch": p.batch_size * p.grad_accum,
                "max_seq_length": p.max_seq_length,
                "epochs": p.epochs,
                "max_steps": p.max_steps,
                "seed": p.seed,
                "train_rows": count_lines(train_path),
                "eval_rows": count_lines(eval_path) if has_eval else 0,
                "gpu": torch.cuda.get_device_name(0),
            }
        )

        # 視覺塔的 no quant_state ，載入時濾掉
        with contextlib.redirect_stdout(_LineFilter(sys.stdout, r"no quant_state found")):
            model, tokenizer = FastModel.from_pretrained(
                model_name=task.base_model,
                max_seq_length=p.max_seq_length,
                load_in_4bit=True,
                full_finetuning=False,
            )

        model = FastModel.get_peft_model(
            model,
            finetune_vision_layers=False,
            finetune_language_layers=True,
            finetune_attention_modules=True,
            finetune_mlp_modules=True,
            r=p.lora_r,
            lora_alpha=p.lora_alpha,
            lora_dropout=0,
            bias="none",
            use_gradient_checkpointing="unsloth",
            random_state=p.seed,
        )

        before_gb = torch.cuda.mem_get_info()[0] / 1024**3
        moved = move_vision_tower(model, "cpu")
        after_gb = torch.cuda.mem_get_info()[0] / 1024**3
        log.info(f"視覺塔搬到 CPU（{moved or '找不到，略過'}）：可用顯存 {before_gb:.2f} → {after_gb:.2f} GB")

        tokenizer = get_chat_template(tokenizer, chat_template="gemma-3")

        train_dataset = load_jsonl_dataset(train_path, tokenizer)
        eval_dataset = load_jsonl_dataset(eval_path, tokenizer) if has_eval else None
        log.info(
            f"資料集 {dataset_hash}：訓練 {len(train_dataset)} 筆"
            + (f"，評測 {len(eval_dataset)} 筆" if eval_dataset else "，沒有評測資料")
        )

        config = SFTConfig(
            output_dir=str(run_dir / "checkpoints"),
            dataset_text_field="text",
            per_device_train_batch_size=p.batch_size,
            per_device_eval_batch_size=1,
            gradient_accumulation_steps=p.grad_accum,
            warmup_steps=5,
            num_train_epochs=p.epochs,
            max_steps=p.max_steps,
            learning_rate=p.learning_rate,
            logging_steps=1,
            # 顯存吃緊時把優化器狀態分頁到主記憶體，避免單步峰值爆掉
            optim="paged_adamw_8bit",
            weight_decay=0.001,
            lr_scheduler_type="linear",
            seed=p.seed,
            # 每個 epoch 存一次，結束時取 eval_loss 最低的那個，而不是最後一個
            save_strategy="epoch" if eval_dataset else "no",
            eval_strategy="epoch" if eval_dataset else "no",
            load_best_model_at_end=bool(eval_dataset),
            metric_for_best_model="eval_loss",
            greater_is_better=False,
            save_total_limit=2,
            # 每 50 步清一次快取，降低碎片化，略為變慢
            torch_empty_cache_steps=50,
            report_to="mlflow",
            run_name=run_name,
        )

        trainer = SFTTrainer(
            model=model,
            tokenizer=tokenizer,
            train_dataset=train_dataset,
            eval_dataset=eval_dataset,
            args=config,
        )

        # 只對助理的回答算 loss，使用者的提問不算，能提升微調效果
        # gemma-3 的回合標記必須明寫：用預設值會對不上而讓遮罩失效，
        # 失效時模型連「使用者會怎麼問」一起學，推論時就會複誦需求
        trainer = train_on_responses_only(
            trainer,
            instruction_part="<start_of_turn>user\n",
            response_part="<start_of_turn>model\n",
        )

        torch.cuda.reset_peak_memory_stats()
        stats = trainer.train()

        peak_gb = torch.cuda.max_memory_reserved() / 1024**3
        mlflow.log_metrics(
            {
                "train_runtime_sec": stats.metrics["train_runtime"],
                "final_train_loss": stats.metrics["train_loss"],
                "peak_vram_gb": round(peak_gb, 3),
            }
        )
        log.info(f"訓練完成，耗時 {stats.metrics['train_runtime'] / 60:.1f} 分鐘，峰值顯存 {peak_gb:.1f} GB")

        if eval_dataset:
            metrics = trainer.evaluate()
            eval_loss = float(metrics["eval_loss"])
            mlflow.log_metric("best_eval_loss", eval_loss)
            log.info(f"最佳 eval_loss：{eval_loss:.4f}")

        lora_dir = run_dir / "lora"
        model.save_pretrained(str(lora_dir))
        tokenizer.save_pretrained(str(lora_dir))
        mlflow.log_artifacts(str(lora_dir), artifact_path="lora")
        log.info(f"LoRA adapter：{lora_dir}")

        gguf_dir = run_dir / "gguf"
        move_vision_tower(model, "cuda")
        log.info(f"匯出 GGUF（{p.gguf_quant}），會花幾分鐘⋯⋯")
        model.save_pretrained_gguf(str(gguf_dir), tokenizer, quantization_method=p.gguf_quant)
        found = [f for f in sorted(run_dir.rglob("*.gguf")) if "mmproj" not in f.name]
        if not found:
            raise AipError("找不到產生的 .gguf 檔，請檢查上面的輸出。")
        gguf_path = found[0]
        size_gb = gguf_path.stat().st_size / 1024**3
        # 存 GGUF 路徑。
        mlflow.log_params({"gguf_path": str(gguf_path)})
        mlflow.log_metric("gguf_size_gb", round(size_gb, 3))
        log.info(f"GGUF：{gguf_path}（{size_gb:.1f} GB）")
