"""
aip：資料、訓練、閘門、部署的單一指令入口。

    aip preprocess --task sdxl-prompt              建立（或沿用）有版本的資料集
    aip train      --task sdxl-prompt --sweep 0    用 sweep 第 0 組參數訓練一次
    aip gate       --task sdxl-prompt              沒有比現役好就失敗
    aip deploy     --task sdxl-prompt              candidate → :vN → 測試 → :latest
    aip rollback   --task sdxl-prompt [--to v2]    列出版本，或切回舊版
    aip rag ...    --kb pokemon                    知識庫管線，見 aiplat/rag/commands.py

訓練參數在 training/tasks/<任務>.yaml，知識庫設定在 rag/<知識庫>/kb.yaml。
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from datetime import datetime

from . import dataset, evaluate, logs, registry
from .config import AipError, Task, load_task, mlflow_uri
from .ollama import OllamaClient, OllamaError, parse_parameters
from .rag import commands as rag_commands

log = logging.getLogger(__name__)

OLLAMA_URL = "http://ollama:11434"


# ---------------------------------------------------------------- 資料與訓練


def cmd_preprocess(args, task: Task) -> None:
    """
    aip preprocess：建立或沿用資料集，印出摘要。

    Args:
        args: 解析後的命令列參數
        task: 任務設定
    """
    result = dataset.build(task.data_dir / task.source, task.data_dir, eval_size=task.eval_size, seed=args.seed)
    counts = result.manifest["counts"]
    log.info(f"資料集 {result.hash}（{'新建立' if result.created else '已存在，沿用'}）")
    log.info(f"  位置    {result.path}")
    log.info(f"  訓練集  {counts['train']} 筆")
    log.info(f"  驗證集  {counts['eval']} 筆")
    log.info(f"  略過    {counts['skipped']} 筆")
    for note in result.manifest.get("notes", []):
        log.info(f"  · {note}")


def cmd_train(args, task: Task) -> None:
    """
    aip train：用 sweep 第 N 組參數訓練一次。

    Args:
        args: 解析後的命令列參數
        task: 任務設定
    """
    from . import train  # torch / unsloth 只在訓練映像檔裡有

    params = task.train_params(args.sweep)
    dataset_hash, dataset_dir = dataset.resolve(task.data_dir, args.dataset)
    # gpu pool 只有 1 個名額，此時還是 RUNNING 的 run 一定是被強制結束後留下的
    for name in registry.kill_stale_runs(mlflow_uri(), task.name):
        log.info(f"把殘留的 run 標成 KILLED：{name}")
    run_name = f"{task.name}-{datetime.now():%Y%m%d-%H%M%S}-s{args.sweep}"
    log.info(f"資料集 {dataset_hash}，sweep[{args.sweep}]：{task.sweep[args.sweep] or '（train 區塊原值）'}")
    train.run(task, params, dataset_dir, run_name)


def cmd_gate(args, task: Task) -> None:
    """
    aip gate：最好的 run 沒比現役好就丟 AipError，好就標成 candidate。

    Args:
        args: 解析後的命令列參數
        task: 任務設定
    """
    uri, model = mlflow_uri(), task.ollama_model
    dataset_hash, _ = dataset.resolve(task.data_dir, args.dataset)
    try:
        best = registry.best_run(uri, task.name, dataset_hash)
    except LookupError as exc:
        raise AipError(str(exc)) from exc

    champion = registry.alias_eval_loss(uri, model, registry.CHAMPION)
    log.info(f"候選：{best.run_name}  eval_loss={best.eval_loss:.4f}")
    if champion is None:
        log.info("現役：（還沒有 champion，第一次上架）")
    else:
        threshold = champion * (1.0 - args.min_improvement)
        log.info(f"現役：eval_loss={champion:.4f}　通過門檻 <= {threshold:.4f}")
        if best.eval_loss > threshold:
            raise AipError(f"[未通過] 新模型沒有比現役好，不會上架。{model}@champion 維持不變。")

    version = registry.register_candidate(uri, model, best, dataset_hash=dataset_hash)
    log.info(f"[通過] 已登錄 {model} version {version}，alias=candidate")


# ---------------------------------------------------------------- 部署


def _smoke(client: OllamaClient, task: Task, tag: str) -> None:
    """
    對指定的 tag 做冒煙測試，沒過就丟 AipError。

    Args:
        client: Ollama 客戶端
        task: 任務設定，提供測試題目
        tag: 要測的模型，例如 gemma3-sdxl:v3
    """
    # 提問套上和訓練資料相同的指令包裝，模型是在那個形狀上訓練的。
    content = dataset.build_user_content(task.smoke_request, task.smoke_format, None)
    if content is None:
        raise AipError(f"smoke_test.format 是 {task.smoke_format}，不是 tags 或 detailed")
    log.info(f"冒煙測試 {tag}：「{task.smoke_request}」")
    answer = client.chat(tag, content)
    log.info(f"  模型回應：{answer[:160]}{'⋯' if len(answer) > 160 else ''}")
    verdict = evaluate.check(answer)
    if not verdict.passed:
        raise AipError("冒煙測試沒過：" + "；".join(verdict.problems))
    log.info("  檢查通過")


def _publish(client: OllamaClient, model: str, tag: str, gguf: str) -> None:
    """
    上傳 GGUF 並建成 Ollama 的 tag，沿用 :latest 的對話模板，只換權重。

    Args:
        client: Ollama 客戶端
        model: 不含 tag 的模型名稱
        tag: 要建立的名稱，例如 gemma3-sdxl:v3
        gguf: GGUF 檔的路徑
    """
    from pathlib import Path

    gguf_path = Path(gguf)
    if not gguf_path.is_file():
        raise AipError(f"找不到 GGUF：{gguf_path}")

    digest = client.file_digest(gguf_path)
    if client.blob_exists(digest):
        log.info(f"blob 已存在，略過上傳（{digest[:19]}…）")
    else:
        log.info(f"上傳 {gguf_path.stat().st_size / 1024**3:.1f} GB 到 Ollama⋯⋯")
        client.push_blob(gguf_path, digest)

    existing = client.show(f"{model}:latest") or {}
    fields = {k: existing[k] for k in ("template", "system") if existing.get(k)}
    if existing.get("parameters"):
        fields["parameters"] = parse_parameters(existing["parameters"])
    if not existing:
        log.info(f"找不到既有的 {model}:latest，建立最精簡的模型。輸出格式不對的話要手動補 TEMPLATE。")
    if client.show(tag):
        log.info(f"注意：{tag} 已存在，會被覆蓋")
    log.info(f"建立 {tag}⋯⋯")
    client.create(tag, files={gguf_path.name: digest}, **fields)


def cmd_deploy(args, task: Task) -> None:
    """
    aip deploy：candidate → :vN → 測試 → 切 :latest → 再測，全部通過才標 champion。

    Args:
        args: 解析後的命令列參數
        task: 任務設定
    """
    # :latest 只在測試通過後才動；切過去才發現壞掉，就當場切回去。
    # champion 最後才標，任何一步失敗，Registry 和 Ollama 都還是一致的。
    uri, model = mlflow_uri(), task.ollama_model
    client = OllamaClient(args.ollama_url)

    candidate = registry.alias_version(uri, model, registry.CANDIDATE)
    if candidate is None:
        raise AipError(f"Registry 裡沒有 {model}@candidate。先讓閘門通過。")
    champion = registry.alias_version(uri, model, registry.CHAMPION)
    if champion and champion.version == candidate.version:
        log.info(f"version {candidate.version} 已經是 champion，沒有東西要部署")
        return
    gguf = candidate.params.get("gguf_path")
    if not gguf:
        raise AipError(f"run {candidate.run_id} 沒有記錄 gguf_path")

    tag = f"{model}:v{candidate.version}"
    latest = f"{model}:latest"
    previous = client.tag_of_latest(model)
    if previous == tag:
        raise AipError(f"{latest} 目前就指向 {tag}，但 Registry 的 champion 不是它。先用 aip rollback 對齊兩邊再部署。")

    _publish(client, model, tag, gguf)
    _smoke(client, task, tag)

    client.copy(tag, latest)
    log.info(f"{latest} 現在指向 {tag}（原本是 {previous or '無'}）")
    try:
        _smoke(client, task, latest)
    except (AipError, OllamaError):
        if previous:
            client.copy(previous, latest)
            log.warning(f"已把 {latest} 切回 {previous}")
        else:
            log.warning("沒有可以回滾的舊版本（這是第一次上架）")
        raise

    registry.set_alias(uri, model, registry.CHAMPION, candidate.version)
    log.info(f"完成。Registry：{model} version {candidate.version} 標記為 champion")


def cmd_rollback(args, task: Task) -> None:
    """
    aip rollback：不帶 --to 就列出版本，帶了就把 :latest 和 champion 一起切回去。

    Args:
        args: 解析後的命令列參數
        task: 任務設定
    """
    model = task.ollama_model
    client = OllamaClient(args.ollama_url)
    versions = client.versions(model)
    current = client.tag_of_latest(model)
    if not versions:
        raise AipError(f"Ollama 裡找不到任何 {model}:vN")

    if not args.to:
        log.info(f"「{task.name}」目前在 Ollama 裡的版本：\n")
        for number in reversed(versions):
            tag = f"{model}:v{number}"
            log.info(f"  {tag:<28}{'  ← :latest' if tag == current else ''}")
        log.info(f"\n切換：aip rollback --task {task.name} --to v<版本號>")
        return

    # 允許 v2、2、gemma3-sdxl:v2 三種寫法
    number = args.to.split(":")[-1].lstrip("v")
    if not number.isdigit() or int(number) not in versions:
        raise AipError(f"沒有這個版本：{args.to}。現有的：{'、'.join(f'v{n}' for n in versions)}")

    target = f"{model}:v{number}"
    client.copy(target, f"{model}:latest")
    log.info(f"{model}:latest 現在指向 {target}（原本是 {current or '無'}）")
    try:
        registry.set_alias(mlflow_uri(), model, registry.CHAMPION, number)
        log.info(f"Registry：{model}@champion → version {number}")
    except Exception as exc:  # Ollama 已經切好，Registry 失敗不該讓整件事算失敗
        log.warning(f"注意：Ollama 已切換，但 Registry 的 champion 沒更新（{exc}）")


# ---------------------------------------------------------------- 進入點


def _parser() -> argparse.ArgumentParser:
    """
    建立 aip 的命令列解析器：五個訓練子指令，加上 rag。

    Returns:
        ArgumentParser
    """
    parser = argparse.ArgumentParser(prog="aip", description="ai-platform 訓練與部署工具")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, func, help_text):
        """
        新增一個子指令，並加上共用的 --task、--training-dir。

        Args:
            name: 子指令名稱
            func: 要執行的 cmd_* 函式
            help_text: --help 顯示的說明

        Returns:
            這個子指令的解析器
        """
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--task", required=True, help="任務名，對應 tasks/<任務>.yaml")
        p.add_argument("--training-dir", default="/training", help="training/ 的路徑")
        p.set_defaults(func=func)
        return p

    p = add("preprocess", cmd_preprocess, "建立有版本的資料集")
    p.add_argument("--seed", type=int, default=42)

    p = add("train", cmd_train, "訓練一次")
    p.add_argument("--sweep", type=int, default=0, help="用 yaml 裡 sweep 的第幾組參數")
    p.add_argument("--dataset", default=dataset.CURRENT, help="資料集 hash，預設 current")

    p = add("gate", cmd_gate, "品質閘門")
    p.add_argument("--dataset", default=dataset.CURRENT)
    p.add_argument("--min-improvement", type=float, default=0.0, help="要求的相對改善幅度，0 代表只要不變差就通過")

    p = add("deploy", cmd_deploy, "把 candidate 上線")
    p.add_argument("--ollama-url", default=OLLAMA_URL)

    p = add("rollback", cmd_rollback, "切回舊版本")
    p.add_argument("--to", default=None, help="例如 v2。不給就只列出版本")
    p.add_argument("--ollama-url", default=OLLAMA_URL)

    rag_commands.register(sub)
    return parser


def main(argv: list[str] | None = None) -> None:
    """
    aip 的進入點：解析參數、讀任務設定、執行子指令；預期中的錯誤印成 [中止] 並以 1 結束。

    Args:
        argv: 命令列參數，None 代表讀 sys.argv
    """
    args = _parser().parse_args(argv)
    logs.setup()
    # 在容器裡 aip 是 PID 1，沒有自己處理的訊號一律會被忽略。
    # 收到 docker stop 的 SIGTERM 時改成丟例外，with mlflow.start_run 才會正常結束，
    # run 會被標成 FAILED，而不是一直卡在 RUNNING。
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit("[中止] 收到停止訊號"))
    try:
        # rag 子指令沒有訓練任務，不讀 tasks/<任務>.yaml
        task = load_task(args.training_dir, args.task) if getattr(args, "needs_task", True) else None
        args.func(args, task)
    except (AipError, OllamaError, FileNotFoundError, ValueError) as exc:
        message = str(exc)
        sys.exit(message if message.startswith("[") else f"[中止] {message}")


if __name__ == "__main__":
    main()
