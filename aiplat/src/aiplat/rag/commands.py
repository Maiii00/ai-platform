"""
aip rag：知識庫管線的子指令。所有設定都在 rag/<知識庫>/kb.yaml。

語料來源（每個來源各跑一次）：
    aip rag fetch    --kb pokemon --source dex             抓原始資料
    aip rag build    --kb pokemon --source dex             產生語料並凍結成有 hash 的快照
    aip rag validate --kb pokemon --source dex [--version] 依 validate 規則檢查語料

知識庫（所有來源合成一個 Open WebUI 知識庫）：
    aip rag index    --kb pokemon             建立「標題 @版本」知識庫並上傳語料
    aip rag stage    --kb pokemon             staging 模型 = 正式模型 + 新知識庫
    aip rag eval     --kb pokemon             用 staging 模型跑評測
    aip rag gate     --kb pokemon             和現役比較，沒過就失敗
    aip rag promote  --kb pokemon             正式模型切到新知識庫
    aip rag rollback --kb pokemon [--to 版本] 列出版本，或切回舊版本
    aip rag adopt    --kb pokemon --knowledge <ID> [--confirm]
                                              既有的知識庫內容一致時，登記成目前版本
    aip rag baseline --kb pokemon             用正式模型評測線上版本，分數當作 gate 的基準
    aip rag cleanup  --kb pokemon [--dry-run] 刪掉不再保留的舊版本知識庫與檔案（kb.yaml 的 keep）
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shlex
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ..config import AipError
from . import corpus, versions
from .config import KnowledgeBase, load_kb
from .openwebui import OpenWebUI

# index 發現版本已經上線時用這個 exit code 結束，DAG 會把後面的 task 都標成略過
SKIP_EXIT = 99


# ---------------------------------------------------------------- 語料來源


def cmd_fetch(args, _task) -> None:
    """
    aip rag fetch：執行來源的 fetch 指令；沒有設定就略過。

    Args:
        args: 解析後的命令列參數
        _task: 不使用（rag 指令沒有訓練任務）
    """
    source = load_kb(args.rag_dir, args.kb).source(args.source)
    if source.fetch_cmd is None:
        print(f"{source.name} 沒有設定 fetch，略過")
        return
    corpus.run(source.fetch_cmd, source.work_dir)


def cmd_build(args, _task) -> None:
    """
    aip rag build：執行來源的 build 指令，再把產出凍結成快照。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    source = load_kb(args.rag_dir, args.kb).source(args.source)
    corpus.run(source.build_cmd, source.work_dir)
    snap = corpus.snapshot(source)
    print(f"語料 {snap.hash}（{'新建立' if snap.created else '內容沒變，沿用既有版本'}）")
    print(f"  位置  {snap.path}")
    print(f"  檔案  {snap.manifest['file_count']} 個，共 {snap.manifest['total_bytes'] / 1024:.0f} KB")


def cmd_validate(args, _task) -> None:
    """
    aip rag validate：檢查語料，有任何問題就丟 AipError。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    source = load_kb(args.rag_dir, args.kb).source(args.source)
    version, path = corpus.resolve(source, args.version)
    count, problems = corpus.validate(source, path)
    print(
        f"檢查語料 {source.name} {version}：{count} 個檔案，"
        f"必須符合 {len(source.require)} 條、禁止 {len(source.forbid)} 條規則",
        flush=True,
    )
    if problems:
        raise AipError("[未通過]\n  " + "\n  ".join(problems))
    print("[通過]")


# ---------------------------------------------------------------- 知識庫


def _is_ours(item: dict, kb: KnowledgeBase) -> bool:
    """
    模型的知識庫清單裡，這一項是不是這個知識庫（任何版本，包含手動建立的「標題」）。

    Args:
        item: 模型 meta.knowledge 的一項
        kb: 知識庫設定

    Returns:
        是不是
    """
    name = str(item.get("name", ""))
    return item.get("type") == "collection" and (name == kb.title or name.startswith(f"{kb.title} @"))


def _swap_knowledge(items: list | None, kb: KnowledgeBase, record: dict) -> list:
    """
    把模型知識庫清單裡屬於這個知識庫的項目換成指定版本，其他知識庫原樣保留。

    Args:
        items: 模型 meta.knowledge
        kb: 知識庫設定
        record: 要換上的版本紀錄

    Returns:
        新的 meta.knowledge
    """
    new = {
        "id": record["knowledge_id"],
        "name": record["knowledge_name"],
        "type": "collection",
        "description": kb.description,
    }
    result, placed = [], False
    for item in items or []:
        if isinstance(item, dict) and _is_ours(item, kb):
            if not placed:  # 放在原本的位置，順序不變
                result.append(new)
                placed = True
            continue
        result.append(item)
    return result if placed else [*result, new]


def _production(client: OpenWebUI, kb: KnowledgeBase) -> dict:
    """
    讀正式模型，不存在就丟 AipError。

    Args:
        client: Open WebUI 客戶端
        kb: 知識庫設定

    Returns:
        模型
    """
    model = client.get_model(kb.model)
    if model is None:
        raise AipError(f"Open WebUI 找不到模型 '{kb.model}'（kb.yaml 的 model）")
    return model


def _corpus_files(kb: KnowledgeBase) -> list[Path]:
    """
    列出各來源 current 快照裡的所有語料檔案。

    Args:
        kb: 知識庫設定

    Returns:
        檔案清單
    """
    files = []
    for source in kb.sources.values():
        _, path = corpus.resolve(source)
        files += sorted(p for p in (path / "files").rglob("*") if p.is_file())
    return files


def _corpus_entries(kb: KnowledgeBase) -> list[tuple[str, Path, str]]:
    """
    列出各來源 current 快照裡的所有語料檔案，內容 hash 直接讀 manifest，不用重算。

    Args:
        kb: 知識庫設定

    Returns:
        [(「來源/相對路徑」, 檔案路徑, sha256)]
    """
    entries = []
    for name, source in kb.sources.items():
        _, path = corpus.resolve(source)
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        for rel, digest in sorted(manifest["files"].items()):
            entries.append((f"{name}/{rel}", path / "files" / rel, digest))
    return entries


def _dedupe(entries: list[tuple[str, Path, str]]) -> tuple[list[tuple[str, Path, str]], dict[str, str]]:
    """
    去掉內容完全相同的檔案，保留排在前面的那個。Open WebUI 不接受同一個知識庫有重複內容。

    Args:
        entries: _corpus_entries() 的結果

    Returns:
        (要放進知識庫的檔案, {略過的檔名: 內容相同而保留的檔名})
    """
    kept, skipped = [], {}
    seen: dict[str, str] = {}
    for key, path, digest in entries:
        if digest in seen:
            skipped[path.name] = seen[digest]
            continue
        seen[digest] = path.name
        kept.append((key, path, digest))
    return kept, skipped


def _remote_name(item: dict) -> str:
    """
    Open WebUI 檔案的檔名（不含資料夾）。

    Args:
        item: list_files() 的一項

    Returns:
        檔名
    """
    name = str(item.get("filename") or (item.get("meta") or {}).get("name") or "")
    return name.replace("\\", "/").rsplit("/", 1)[-1]


def _reusable(kb: KnowledgeBase, version: str) -> dict[tuple[str, str], str]:
    """
    其他版本已經上傳過的檔案：內容一樣就能直接加進新知識庫，不用重新上傳。

    Args:
        kb: 知識庫設定
        version: 正在建立的版本（不算在內）

    Returns:
        {(「來源/相對路徑」, sha256): 檔案 ID}
    """
    found = {}
    for r in versions.all_records(kb):  # 由舊到新，新的蓋過舊的
        if r["version"] == version or r.get("status") == "deleted":
            continue
        for key, info in (r.get("files") or {}).items():
            found[(key, info["sha256"])] = info["file_id"]
    return found


def _sync_files(kid: str, todo: list[tuple[str, Path, str]], reuse: dict, workers: int, on_done) -> list[str]:
    """
    平行把檔案放進知識庫：其他版本有同樣內容的就沿用那個檔案，沒有（或沿用失敗）才上傳。

    Args:
        kid: 知識庫 ID
        todo: 要放進去的檔案
        reuse: _reusable() 的結果
        workers: 同時處理幾個（建議和 embedding 並行數一樣）
        on_done: 每完成一個就呼叫 on_done(「來源/相對路徑」, sha256, 檔案 ID)，在主執行緒執行

    Returns:
        失敗清單，每項是「檔名：原因」
    """
    local = threading.local()  # requests.Session 不保證執行緒安全，每個執行緒各用一個

    def one(key: str, path: Path, digest: str) -> tuple[str | None, str, str | None]:
        """回傳 (檔案 ID, 沿用或上傳, 失敗原因)。"""
        if not hasattr(local, "client"):
            local.client = OpenWebUI()
        old = reuse.get((key, digest))
        if old:
            try:
                local.client.add_file(kid, old)
                return old, "沿用", None
            except AipError:
                pass  # 舊檔案可能已經被清理掉，改成重新上傳
        try:
            fid = local.client.upload(path, kid)
            for _ in range(120):  # 同步模式回應時通常已處理完，保險起見再等最多 2 分鐘
                status, error = local.client.file_status(fid)
                if status not in ("pending", "processing"):
                    break
                time.sleep(1)
        except AipError as exc:
            return None, "上傳", f"{path.name}：{exc}"
        if status != "completed":
            return None, "上傳", f"{path.name}：{status} {error or ''}".strip()
        return fid, "上傳", None

    failures, done, started = [], 0, time.monotonic()
    modes: defaultdict[str, int] = defaultdict(int)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(one, *item): item for item in todo}
        for future in as_completed(futures):
            key, _, digest = futures[future]
            fid, mode, problem = future.result()
            done += 1
            if problem:
                failures.append(problem)
            else:
                modes[mode] += 1
                on_done(key, digest, fid)
            if done % 200 == 0 or done == len(todo):
                minutes = (time.monotonic() - started) / 60
                print(
                    f"  {done}/{len(todo)}（{minutes:.1f} 分鐘，沿用 {modes['沿用']}、"
                    f"上傳 {modes['上傳']}、失敗 {len(failures)}）",
                    flush=True,
                )
    return failures


def cmd_index(args, _task) -> None:
    """
    aip rag index：用各來源 current 的語料建立 Open WebUI 知識庫。

    - 其他版本已經上傳過、內容一樣的檔案直接沿用，只上傳新的或改過的。
    - 一建立知識庫就寫紀錄（status=building），中斷後重跑會從缺的檔案接著做。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    version, hashes = versions.compute(kb)
    print(f"知識庫 {kb.name} 版本 {version}（" + "、".join(f"{n}={h}" for n, h in hashes.items()) + "）")

    live = versions.live(kb)
    if live and live["version"] == version:
        versions.set_current(kb, version)
        print(f"版本 {version} 已經在線上，後面的步驟都略過", flush=True)
        sys.exit(SKIP_EXIT)

    entries, skipped = _dedupe(_corpus_entries(kb))
    if skipped:
        print(
            f"略過 {len(skipped)} 個內容重複的檔案（Open WebUI 不接受重複內容），例如："
            + "、".join(f"{a} = {b}" for a, b in list(skipped.items())[:3])
        )
    # 接續中斷時用檔名比對知識庫裡已經有哪些檔案，所以不同來源不能有同名檔案
    dup = [n for n, c in Counter(path.name for _, path, _ in entries).items() if c > 1]
    if dup:
        raise AipError(f"不同來源有同名的檔案，無法比對：{'、'.join(dup[:5])}。請在 build 時加上前綴")

    client = OpenWebUI()
    record = versions.load(kb, version)
    if (
        record
        and record.get("knowledge_id")
        and record.get("status") != "deleted"
        and client.get_knowledge(record["knowledge_id"])
    ):
        kid, name = record["knowledge_id"], record["knowledge_name"]
        print(f"「{name}」已經存在，檢查有沒有缺的檔案", flush=True)
    else:
        name = f"{kb.title} @{version}"
        kid = client.create_knowledge(name, kb.description)["id"]
        record = {
            "version": version,
            "sources": hashes,
            "knowledge_id": kid,
            "knowledge_name": name,
            "status": "building",
            "started_at": versions.now(),
            "files": {},
        }
        # 一建立就寫紀錄：中斷後重跑能接續，cleanup 也找得到這個半成品
        versions.save(kb, record)
        print(f"建立知識庫「{name}」id={kid}", flush=True)
        # 權限照抄正式模型目前用的知識庫，使用者才讀得到新版本
        current_items = [
            x for x in _production(client, kb)["meta"].get("knowledge") or [] if isinstance(x, dict) and _is_ours(x, kb)
        ]
        if current_items:
            copied = client.copy_access(current_items[0]["id"], kid)
            print(f"  存取權限：照抄「{current_items[0]['name']}」（{copied} 條）")
    versions.set_current(kb, version)
    record.setdefault("files", {})

    # 知識庫裡已經有的檔案（中斷前做完的）不用再做
    present = {_remote_name(item): item["id"] for item in client.list_files(kid)}
    todo = []
    for key, path, digest in entries:
        if path.name in present:
            record["files"][key] = {"sha256": digest, "file_id": present[path.name]}
        else:
            todo.append((key, path, digest))
    reuse = _reusable(kb, version)
    can_reuse = sum((key, digest) in reuse for key, _, digest in todo)
    print(
        f"共 {len(entries)} 個檔案：知識庫已有 {len(entries) - len(todo)} 個，"
        f"可沿用其他版本 {can_reuse} 個，要上傳 {len(todo) - can_reuse} 個（同時 {args.workers} 個）",
        flush=True,
    )

    def on_done(key: str, digest: str, fid: str) -> None:
        """記下檔案對照，每 200 個寫一次紀錄，中斷時已完成的部分不會遺失。"""
        record["files"][key] = {"sha256": digest, "file_id": fid}
        if len(record["files"]) % 200 == 0:
            versions.save(kb, record)

    failures = _sync_files(kid, todo, reuse, args.workers, on_done) if todo else []
    versions.save(kb, record)
    if failures:
        raise AipError(
            f"{len(failures)} 個檔案處理失敗，重跑會從缺的檔案接著做，例如：\n  " + "\n  ".join(failures[:5])
        )
    count = client.count_files(kid)
    if count != len(entries):
        raise AipError(f"知識庫裡有 {count} 個檔案，應該要有 {len(entries)} 個")

    record.update(status="ready", file_count=count, indexed_at=record.get("indexed_at") or versions.now())
    versions.save(kb, record)
    print(f"[完成] 「{name}」{count} 個檔案")


def cmd_stage(args, _task) -> None:
    """
    aip rag stage：staging 模型 = 正式模型的設定 + 這個版本的知識庫。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    record = versions.resolve(kb, args.version)
    client = OpenWebUI()
    prod = _production(client, kb)

    meta = dict(prod.get("meta") or {})
    meta["knowledge"] = _swap_knowledge(meta.get("knowledge"), kb, record)
    # 不帶分享設定：staging 只有建立者看得到，不會出現在使用者的模型清單
    client.save_model({**prod, "id": kb.staging_model, "name": f"{prod['name']}（staging）", "meta": meta})
    print(f"{kb.staging_model} → 「{record['knowledge_name']}」，其他設定和 {kb.model} 相同")


def _run_eval(kb: KnowledgeBase, record: dict, model: str) -> dict:
    """
    用指定的模型跑 kb.yaml 的評測指令，摘要存進版本紀錄。

    Args:
        kb: 知識庫設定
        record: 版本紀錄
        model: 要評測的 Open WebUI 模型 ID

    Returns:
        評測摘要（score、passed、total、errors、failed_ids、at、model）
    """
    version = record["version"]
    summary_path = kb.data_dir / "versions" / f"{version}-eval.json"
    summary_path.unlink(missing_ok=True)

    cmd = kb.eval_cmd.format(model=model, summary=summary_path, version=version)
    tags = [f"--tag={name}={h}" for name, h in record["sources"].items()]
    corpus.run(tuple(shlex.split(cmd)) + tuple(tags), kb.root)
    if not summary_path.is_file():
        raise AipError(f"評測沒有寫出摘要：{summary_path}")

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    record["eval"] = {k: summary.get(k) for k in ("score", "passed", "total", "errors", "failed_ids")}
    record["eval"]["at"] = versions.now()
    record["eval"]["model"] = model
    versions.save(kb, record)
    return record["eval"]


def cmd_eval(args, _task) -> None:
    """
    aip rag eval：用 staging 模型跑 kb.yaml 的評測指令，摘要存進版本紀錄。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    _run_eval(kb, versions.resolve(kb, args.version), kb.staging_model)


def cmd_gate(args, _task) -> None:
    """
    aip rag gate：呼叫失敗、必過題沒過、低於最低分、比現役差太多，任何一項就丟 AipError。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    record = versions.resolve(kb, args.version)
    result = record.get("eval")
    if not result:
        raise AipError(f"版本 {record['version']} 還沒有評測結果，先執行 aip rag eval")

    score, gate, problems = result["score"], kb.gate, []
    print(f"候選：{record['version']}  {result['passed']}/{result['total']} = {score:.4f}")
    if result.get("errors"):
        problems.append(f"{result['errors']} 題呼叫失敗")
    missed = sorted(set(gate.must_pass) & set(result.get("failed_ids") or []))
    if missed:
        problems.append(f"必過題沒過：{missed}")
    if score < gate.min_score:
        problems.append(f"分數 {score:.4f} 低於 min_score {gate.min_score}")

    live = versions.live(kb)
    if live and live.get("score") is not None:
        threshold = live["score"] - gate.tolerance
        print(f"現役：{live['version']}  {live['score']:.4f}　通過門檻 >= {threshold:.4f}")
        if score < threshold:
            problems.append(f"分數 {score:.4f} 比現役 {live['score']:.4f} 低超過 {gate.tolerance}")
    else:
        print("現役：（還沒有上線紀錄，只檢查 min_score 與必過題）")

    record["gate"] = {"passed": not problems, "problems": problems, "at": versions.now()}
    versions.save(kb, record)
    if problems:
        raise AipError("[未通過] 不會上線，staging 模型留著方便檢查\n  " + "\n  ".join(problems))
    print("[通過]")


def _switch(kb: KnowledgeBase, record: dict, action: str) -> None:
    """
    把正式模型的知識庫換成指定版本，並寫入上線紀錄。

    Args:
        kb: 知識庫設定
        record: 版本紀錄
        action: promote 或 rollback，記在上線紀錄裡
    """
    client = OpenWebUI()
    if client.get_knowledge(record["knowledge_id"]) is None:
        raise AipError(f"Open WebUI 裡已經沒有「{record['knowledge_name']}」，無法切換")
    prod = _production(client, kb)
    meta = dict(prod.get("meta") or {})
    before = [x["name"] for x in meta.get("knowledge") or [] if isinstance(x, dict) and _is_ours(x, kb)]
    meta["knowledge"] = _swap_knowledge(meta.get("knowledge"), kb, record)
    client.save_model({**prod, "meta": meta})

    versions.add_release(
        kb,
        {
            "version": record["version"],
            "knowledge_id": record["knowledge_id"],
            "score": (record.get("eval") or {}).get("score"),
            "action": action,
            "at": versions.now(),
            "replaced": before,
        },
    )
    print(f"[完成] {kb.model}（{prod['name']}）→ 「{record['knowledge_name']}」（原本是 {'、'.join(before) or '無'}）")


def cmd_promote(args, _task) -> None:
    """
    aip rag promote：閘門通過的版本才能上線。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    record = versions.resolve(kb, args.version)
    if not (record.get("gate") or {}).get("passed"):
        raise AipError(f"版本 {record['version']} 沒有通過閘門，不能上線。要強制切換請用 aip rag rollback")
    _switch(kb, record, "promote")


def cmd_rollback(args, _task) -> None:
    """
    aip rag rollback：不帶 --to 就列出版本，帶了就切過去（不經過閘門）。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    if args.to:
        _switch(kb, versions.resolve(kb, args.to), "rollback")
        return

    live = versions.live(kb)
    records = [r for r in versions.all_records(kb) if versions.is_ready(r)]
    if not records:
        print(f"{kb.name} 還沒有任何版本")
        return
    print(f"「{kb.name}」的版本（由舊到新）：\n")
    for r in records:
        score = (r.get("eval") or {}).get("score")
        gate = (r.get("gate") or {}).get("passed")
        mark = "  ← 線上" if live and live["version"] == r["version"] else ""
        print(
            f"  {r['version']}  {r['indexed_at']}  分數 {score if score is not None else '-'}"
            f"  閘門 {'通過' if gate else ('未通過' if gate is False else '-')}{mark}"
        )
    print(f"\n切換：aip rag rollback --kb {kb.name} --to <版本>")


def _kept_versions(kb: KnowledgeBase) -> set[str]:
    """
    cleanup 要保留的版本：線上版本、最新候選版（current），再加上最近 keep 個上線過的版本。

    Args:
        kb: 知識庫設定

    Returns:
        版本集合
    """
    kept = set()
    with contextlib.suppress(AipError):
        kept.add(versions.current(kb))  # 最新候選版，可能是中斷後要接續的半成品
    released = []
    for rel in reversed(versions.releases(kb)):  # 由新到舊，第一個就是線上版本
        if rel["version"] not in released:
            released.append(rel["version"])
    return kept | set(released[: 1 + kb.keep])


def cmd_cleanup(args, _task) -> None:
    """
    aip rag cleanup：刪掉不再保留的版本的知識庫，以及只有它們用到的檔案。

    保留的版本見 _kept_versions()；正式模型與 staging 模型正在用的知識庫一律不刪。
    手動建立、沒有登記成版本的知識庫不會被碰到。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    records = versions.all_records(kb)
    kept = _kept_versions(kb)
    candidates = [
        r for r in records if r["version"] not in kept and r.get("status") != "deleted" and r.get("knowledge_id")
    ]
    print(f"保留 {len(kept)} 個版本：{'、'.join(sorted(kept)) or '無'}")
    if not candidates:
        print("沒有要清理的版本")
        return

    client = OpenWebUI()
    # 模型正在用的知識庫，就算紀錄說可以刪也不刪，避免紀錄和實際狀況不一致時誤刪
    in_use = set()
    for mid in (kb.model, kb.staging_model):
        model = client.get_model(mid)
        in_use |= {x.get("id") for x in ((model or {}).get("meta") or {}).get("knowledge") or [] if isinstance(x, dict)}

    def file_ids(record: dict) -> set[str]:
        """這個版本用到的檔案；舊紀錄沒有對照表，就問 Open WebUI。"""
        if record.get("files"):
            return {info["file_id"] for info in record["files"].values()}
        if client.get_knowledge(record["knowledge_id"]) is None:
            return set()
        return {item["id"] for item in client.list_files(record["knowledge_id"])}

    referenced = set()
    for r in records:
        if r["version"] in kept and r.get("status") != "deleted" and r.get("knowledge_id"):
            referenced |= file_ids(r)

    for r in candidates:
        if r["knowledge_id"] in in_use:
            print(f"  略過 {r['version']}「{r['knowledge_name']}」：模型還在用")
            continue
        exists = client.get_knowledge(r["knowledge_id"]) is not None
        orphans = file_ids(r) - referenced
        state = r.get("status") or "ready"
        print(
            f"  {'[預覽] ' if args.dry_run else ''}刪除 {r['version']}「{r['knowledge_name']}」"
            f"（{state}，{'知識庫已不存在，' if not exists else ''}只有它用到的檔案 {len(orphans)} 個）",
            flush=True,
        )
        if args.dry_run:
            continue
        if exists:
            client.delete_knowledge(r["knowledge_id"])
        for fid in orphans:
            client.delete_file(fid)
        r.update(status="deleted", deleted_at=versions.now())
        versions.save(kb, r)
    print("[預覽] 去掉 --dry-run 才會真的刪除" if args.dry_run else "[完成]")


def cmd_adopt(args, _task) -> None:
    """
    aip rag adopt：把 Open WebUI 裡已經有的知識庫登記成目前語料的版本，並記成線上版本。
    之後語料沒變，index 就會直接略過，不會重新上傳。

    預設只比對檔名與大小；完全一致且加上 --confirm 才會寫入紀錄。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    version, hashes = versions.compute(kb)
    print(f"目前語料：版本 {version}（" + "、".join(f"{n}={h}" for n, h in hashes.items()) + "）")

    client = OpenWebUI()
    existing = client.get_knowledge(args.knowledge)
    if existing is None:
        raise AipError(f"Open WebUI 找不到知識庫 {args.knowledge}")

    files = _corpus_files(kb)
    local = {p.name: p.stat().st_size for p in files}
    # 內容 → 檔名。Open WebUI 不接受重複內容，所以內容相同的檔案只要有一個在知識庫裡就算有
    groups = defaultdict(list)
    for p in files:
        groups[hashlib.sha256(p.read_bytes()).hexdigest()].append(p.name)
    remote = {}
    for item in client.list_files(args.knowledge):
        meta = item.get("meta") or {}
        name = str(item.get("filename") or meta.get("name") or "")
        # 手動建立的知識庫可能有資料夾（例如 corpus/、corpus-battle/），只比對檔名本身
        remote[name.replace("\\", "/").rsplit("/", 1)[-1]] = meta.get("size")
    print(f"「{existing['name']}」有 {len(remote)} 個檔案，本機語料 {len(local)} 個檔案")

    problems = []
    if len(local) != len(files):
        problems.append("本機語料有重複的檔名，無法用檔名比對")
    absent = set(local) - set(remote)
    # 整組內容都不在知識庫裡，才算真的少了
    missing = sorted(names[0] for names in groups.values() if not set(names) & set(remote))
    covered = sorted(n for names in groups.values() if set(names) & set(remote) for n in names if n in absent)
    if covered:
        print(f"{len(covered)} 個檔案和知識庫裡另一個檔案內容完全相同，視為已存在")
    extra = sorted(map(str, set(remote) - set(local)))
    resized = sorted(n for n in set(local) & set(remote) if remote[n] is not None and remote[n] != local[n])
    if missing:
        problems.append(f"知識庫少了 {len(missing)} 種內容（找不到任何內容相同的檔案），例如：{'、'.join(missing[:5])}")
    if extra:
        problems.append(f"知識庫多了 {len(extra)} 個檔案，例如：{'、'.join(extra[:5])}")
    if resized:
        problems.append(f"{len(resized)} 個檔案大小不同（內容不一樣），例如：{'、'.join(resized[:5])}")
    in_use = [
        x.get("id")
        for x in _production(client, kb)["meta"].get("knowledge") or []
        if isinstance(x, dict) and _is_ours(x, kb)
    ]
    if args.knowledge not in in_use:
        problems.append(f"正式模型 {kb.model} 目前沒有掛這個知識庫")
    if problems:
        raise AipError("[不一致] 不能登記，第一次還是要讓 index 上傳\n  " + "\n  ".join(problems))

    if not args.confirm:
        print("[一致] 確認沒問題後，加上 --confirm 才會登記")
        return
    live = versions.live(kb)
    if live and live["version"] == version:
        print(f"版本 {version} 已經是線上版本，不用登記")
        return

    versions.save(
        kb,
        {
            "version": version,
            "sources": hashes,
            "knowledge_id": args.knowledge,
            "knowledge_name": existing["name"],
            "file_count": len(remote),
            "indexed_at": versions.now(),
            "adopted": True,
        },
    )
    versions.set_current(kb, version)
    versions.add_release(
        kb,
        {
            "version": version,
            "knowledge_id": args.knowledge,
            "score": None,
            "action": "adopt",
            "at": versions.now(),
            "replaced": [],
        },
    )
    print(f"[完成] 「{existing['name']}」登記為版本 {version}，之後語料沒變就不會重新上傳")


def cmd_baseline(args, _task) -> None:
    """
    aip rag baseline：用正式模型評測線上版本，把分數寫進上線紀錄，gate 之後才有比較對象。
    adopt 之後要跑一次；改了題庫也要重跑，新舊版本才是用同一份題目比較。

    Args:
        args: 解析後的命令列參數
        _task: 不使用
    """
    kb = load_kb(args.rag_dir, args.kb)
    live = versions.live(kb)
    if not live:
        raise AipError(f"{kb.name} 還沒有上線版本，先執行 aip rag promote 或 aip rag adopt")
    record = versions.resolve(kb, live["version"])

    # 正式模型掛的必須是線上版本的知識庫，分數才代表這個版本
    in_use = [
        x.get("id")
        for x in _production(OpenWebUI(), kb)["meta"].get("knowledge") or []
        if isinstance(x, dict) and _is_ours(x, kb)
    ]
    if record["knowledge_id"] not in in_use:
        raise AipError(
            f"正式模型 {kb.model} 目前沒有掛「{record['knowledge_name']}」，和上線紀錄不一致。"
            f"先檢查是不是有人手動換過知識庫"
        )

    result = _run_eval(kb, record, kb.model)
    if result.get("errors"):
        raise AipError(
            f"{result['errors']} 題呼叫失敗，分數不可靠，沒有寫進上線紀錄。檢查 Open WebUI 與 LiteLLM 後重跑"
        )
    before = live.get("score")
    versions.set_live_score(kb, result["score"])
    threshold = max(kb.gate.min_score, result["score"] - kb.gate.tolerance)
    print(
        f"[完成] 線上版本 {live['version']}：{result['passed']}/{result['total']} = {result['score']:.4f}"
        f"（原本是 {before if before is not None else '無'}）"
    )
    print(f"之後的新版本至少要 {threshold:.4f} 分，而且必過題全過，才能上線")


# ---------------------------------------------------------------- 命令列


def register(sub) -> None:
    """
    在 aip 的子指令底下加上 rag 與它的子指令。

    Args:
        sub: aip 主解析器的 add_subparsers() 結果
    """
    rag = sub.add_parser("rag", help="知識庫管線")
    rag_sub = rag.add_subparsers(dest="rag_command", required=True)

    def add(name, func, help_text, *, source=False, version=True):
        """
        新增一個 rag 子指令，並加上共用參數。

        Args:
            name: 子指令名稱
            func: 要執行的 cmd_* 函式
            help_text: --help 顯示的說明
            source: 是不是語料來源的指令（要 --source）
            version: 要不要 --version

        Returns:
            這個子指令的解析器
        """
        p = rag_sub.add_parser(name, help=help_text)
        p.add_argument("--kb", required=True, help="知識庫名，對應 rag/<知識庫>/kb.yaml")
        p.add_argument("--rag-dir", default="/rag", help="rag/ 的路徑")
        if source:
            p.add_argument("--source", required=True, help="語料來源名，對應 kb.yaml 的 sources")
        if version:
            p.add_argument("--version", default=corpus.CURRENT, help="語料 hash 或知識庫版本，預設 current")
        p.set_defaults(func=func, needs_task=False)
        return p

    add("fetch", cmd_fetch, "抓原始資料", source=True, version=False)
    add("build", cmd_build, "產生有版本的語料", source=True, version=False)
    add("validate", cmd_validate, "檢查語料", source=True)

    p = add("index", cmd_index, "建立 Open WebUI 知識庫並上傳語料", version=False)
    p.add_argument("--workers", type=int, default=2, help="同時上傳幾個檔案，預設 2")
    add("stage", cmd_stage, "staging 模型指向新知識庫")
    add("eval", cmd_eval, "用 staging 模型跑評測")
    add("gate", cmd_gate, "和現役比較，沒過就失敗")
    add("promote", cmd_promote, "正式模型切到新知識庫")
    p = add("rollback", cmd_rollback, "列出版本，或切回舊版本", version=False)
    p.add_argument("--to", default=None, help="知識庫版本。不給就只列出版本")
    p = add("adopt", cmd_adopt, "把既有的知識庫登記成目前版本，避免重新上傳", version=False)
    p.add_argument("--knowledge", required=True, help="Open WebUI 知識庫 ID")
    p.add_argument("--confirm", action="store_true", help="比對一致時才真的登記；不加就只比對")
    add("baseline", cmd_baseline, "用正式模型評測線上版本，分數當作 gate 的比較基準", version=False)
    p = add("cleanup", cmd_cleanup, "刪掉不再保留的舊版本知識庫與檔案", version=False)
    p.add_argument("--dry-run", action="store_true", help="只列出會刪什麼，不真的刪")
