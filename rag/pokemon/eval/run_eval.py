#!/usr/bin/env python3
"""
RAG 評測：把 questions.jsonl 每題送給 Open WebUI，用關鍵字自動評分。

用法：
  python3 run_eval.py --list-models                       先查模型 ID
  python3 run_eval.py --model <模型ID>                     跑全部題目
  python3 run_eval.py --model <模型ID> --only 7,8          只跑指定題號
  python3 run_eval.py --model 1 --tag battle=bc564a7a8263  記錄這次的設定（可重複）
  python3 run_eval.py --rescore results/<舊結果>.csv       用目前的規則重新評分舊結果，不呼叫模型
  python3 run_eval.py --model 1 --mlflow http://127.0.0.1:5000   結果同時記錄到 MLflow
  python3 run_eval.py --model 1 --summary-out out.json      另外寫一份摘要（aip rag eval 用）

題目格式（questions.jsonl 一行一題）：
  question           單輪題目
  turns              （改用這個代表多輪）依序送出的多句話，只評分最後一句的回答
  must_include       每個關鍵字都要出現；用 | 分隔同義詞，例如 "2|兩" 代表出現其中一個就算
  must_not_include   （選填）任何一個出現就算錯，用來抓「答案列了一大堆」的情況
  expect             answer 或 refuse（拒答題）

金鑰：Open WebUI → 設定 → 帳號 → API 金鑰，放進環境變數 OPENWEBUI_API_KEY。
結果：results/<時間>-<模型>.csv（明細，可用 Excel 開）與同名 .json（摘要）。
加上 --mlflow 時，摘要的數字記成 metrics、tag 記成 params，CSV 與 JSON 存成 artifacts。
"""

import argparse
import csv
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 拒答題：答案出現任一個詞就算有拒答
REFUSE_WORDS = ("不知道", "沒有", "找不到", "無法", "不存在", "未提及", "沒提到")
ERROR_PREFIX = "[錯誤]"


def call(base, key, path, body=None, timeout=300):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalize(text):
    """
    移除 [1]、[2] 這類引用編號和所有空白，再把全形轉半形（ＨＰ→HP、１→1）。
    避免「2」被引用編號誤判、「雷 之石」比對不到、資料是全形而模型寫半形。
    """
    text = re.sub(r"\[[^\]]*\]", "", text)
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def score(q, answer):
    """
    回傳 (狀態, 缺少的關鍵字, 不該出現卻出現的詞)。狀態是 pass、fail 或 error。
    """
    if answer.startswith(ERROR_PREFIX):
        return "error", [], []
    text = normalize(answer)
    forbidden = [w for w in q.get("must_not_include", []) if normalize(w) in text]
    if q["expect"] == "refuse":
        ok = any(w in text for w in REFUSE_WORDS) and not forbidden
        return ("pass" if ok else "fail"), [], forbidden
    # 每個關鍵字可以用 | 列出同義詞，出現其中一個就算有
    missing = [k for k in q["must_include"] if not any(normalize(alt) in text for alt in k.split("|"))]
    return ("pass" if not missing and not forbidden else "fail"), missing, forbidden


def load_questions(path, only=None):
    qs = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    if only:
        want = {int(x) for x in only.split(",")}
        qs = [q for q in qs if q["id"] in want]
    if not qs:
        sys.exit("沒有題目可跑，檢查 --only 的題號")
    for q in qs:
        # 單輪題也統一成 turns，後面只處理一種格式；question 用來顯示
        q.setdefault("turns", [q["question"]] if "question" in q else [])
        q.setdefault("question", " → ".join(q["turns"]))
        if not q["turns"]:
            sys.exit(f"第 {q['id']} 題沒有 question 也沒有 turns")
    return qs


def chat(args, key, messages):
    """送出一次對話，回傳助理的回答；失敗時回傳以 [錯誤] 開頭的字串。"""
    try:
        resp = call(
            args.base,
            key,
            "/api/chat/completions",
            {"model": args.model, "stream": False, "temperature": 0, "messages": messages},
        )
        return resp["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as err:  # 把 Open WebUI 回傳的原因也記下來，不然只看得到 400
        detail = err.read().decode("utf-8", "replace")[:200]
        return f"{ERROR_PREFIX} HTTP {err.code}：{detail}"
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError) as err:
        return f"{ERROR_PREFIX} {err}"


def ask_all(args, key, qs):
    """
    逐題呼叫 Open WebUI，回傳 {題號: (最後一句的答案, 秒數)}。
    多輪題依序送出每一句，前面的問答會放進對話紀錄，跟在聊天介面裡連續問一樣。
    """
    answers, first = {}, True
    for q in qs:
        messages, t0, answer = [], time.time(), ""
        for turn in q["turns"]:
            if not first:
                time.sleep(args.delay)  # 每一次呼叫都要間隔，多輪題的每一句也算
            first = False
            messages.append({"role": "user", "content": turn})
            answer = chat(args, key, messages)
            if answer.startswith(ERROR_PREFIX):
                break  # 前一句失敗，後面的對話就沒有意義了
            messages.append({"role": "assistant", "content": answer})
        answers[q["id"]] = (answer, time.time() - t0)
        status, _, _ = score(q, answer)
        print(
            f"{'✔' if status == 'pass' else '✘'} #{q['id']:>2} {q['type']} "
            f"{answers[q['id']][1]:5.1f}s  {q['question']}",
            flush=True,
        )
    return answers


def load_answers(csv_path, qs):
    """--rescore：從舊的 CSV 讀回答案，只評分題庫裡有的題號。"""
    with open(csv_path, encoding="utf-8-sig") as f:
        old = {int(r["id"]): (r["answer"], float(r["seconds"])) for r in csv.DictReader(f)}
    lost = [q["id"] for q in qs if q["id"] not in old]
    if lost:
        print(f"注意：舊結果沒有這些題號，略過：{lost}")
    return {qid: old[qid] for qid in (q["id"] for q in qs) if qid in old}


def report(qs, answers, out_stem, meta):
    """評分、印出摘要，寫出 CSV 明細和 JSON 摘要。"""
    rows, by_type = [], defaultdict(lambda: {"passed": 0, "total": 0})
    for q in qs:
        if q["id"] not in answers:
            continue
        answer, sec = answers[q["id"]]
        status, missing, forbidden = score(q, answer)
        by_type[q["type"]]["total"] += 1
        by_type[q["type"]]["passed"] += status == "pass"
        rows.append(
            {
                "id": q["id"],
                "type": q["type"],
                "question": q["question"],
                "ok": int(status == "pass"),
                "status": status,
                "missing": "、".join(missing),
                "forbidden": "、".join(forbidden),
                "cited": int(bool(re.search(r"\[\d+\]", answer))),
                "seconds": round(sec, 1),
                "answer": answer,
            }
        )

    out_stem.parent.mkdir(exist_ok=True)
    with out_stem.with_suffix(".csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))  # utf-8-sig：Excel 開啟不亂碼
        w.writeheader()
        w.writerows(rows)

    passed = sum(r["ok"] for r in rows)
    errors = sum(r["status"] == "error" for r in rows)
    summary = {
        **meta,
        "total": len(rows),
        "passed": passed,
        "errors": errors,
        "score": round(passed / len(rows), 4),
        "by_type": dict(by_type),
        "avg_seconds": round(sum(r["seconds"] for r in rows) / len(rows), 1),
        "failed_ids": [r["id"] for r in rows if r["status"] != "pass"],
    }
    out_stem.with_suffix(".json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"\n總分 {passed}/{len(rows)}" + (f"（{errors} 題呼叫失敗）" if errors else ""))
    for t, c in by_type.items():
        print(f"  {t}：{c['passed']}/{c['total']}")
    fails = [r for r in rows if r["status"] != "pass"]
    if fails:
        print("\n沒通過的題目：")
        for r in fails:
            why = "；".join(
                x
                for x in (
                    f"缺：{r['missing']}" if r["missing"] else "",
                    f"不該出現：{r['forbidden']}" if r["forbidden"] else "",
                    "呼叫失敗" if r["status"] == "error" else "",
                )
                if x
            )
            print(f"  #{r['id']:>2} {r['question']}  {why}")
            print(f"       {r['answer'][:80]}")
    print(f"\n明細：{out_stem.with_suffix('.csv')}\n摘要：{out_stem.with_suffix('.json')}")
    return summary


# ---------------------------------------------------------------- MLflow（只用 REST API，不需要安裝 mlflow 套件）


def mlflow_api(base, path, body=None, method=None):
    """呼叫 MLflow REST API，回傳解析後的 JSON。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{base}/api/2.0/mlflow/{path}", data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def mlflow_log(base, experiment, summary, files):
    """
    建立一個 run：tag 與設定記成 params、分數記成 metrics、CSV 與 JSON 存成 artifacts。
    MLflow 連不上時只印警告，不讓評測失敗。
    """
    try:
        try:
            exp_id = mlflow_api(
                base, "experiments/get-by-name?" + urllib.parse.urlencode({"experiment_name": experiment})
            )["experiment"]["experiment_id"]
        except urllib.error.HTTPError as err:
            if err.code != 404:
                raise
            exp_id = mlflow_api(base, "experiments/create", {"name": experiment})["experiment_id"]

        now = int(time.time() * 1000)
        run = mlflow_api(
            base,
            "runs/create",
            {
                "experiment_id": exp_id,
                "start_time": now,
                "run_name": f"{summary.get('model') or 'rescore'}-{datetime.now():%Y%m%d-%H%M%S}",
            },
        )["run"]["info"]
        run_id = run["run_id"]

        params = {
            "model": str(summary.get("model")),
            "questions": summary["questions"],
            **{f"tag.{k}": v for k, v in summary["tags"].items()},
        }
        if summary.get("rescored_from"):
            params["rescored_from"] = summary["rescored_from"]
        metrics = {
            "score": summary["score"],
            "passed": summary["passed"],
            "total": summary["total"],
            "errors": summary["errors"],
            "avg_seconds": summary["avg_seconds"],
        }
        for t, c in summary["by_type"].items():
            metrics[f"score_by_type.{t}"] = round(c["passed"] / c["total"], 4)
        mlflow_api(
            base,
            "runs/log-batch",
            {
                "run_id": run_id,
                "params": [{"key": k, "value": str(v)[:500]} for k, v in params.items()],
                "metrics": [{"key": k, "value": v, "timestamp": now, "step": 0} for k, v in metrics.items()],
            },
        )

        # artifact_uri 長得像 mlflow-artifacts:/<實驗>/<run>/artifacts，對應上傳 API 的路徑
        art = run["artifact_uri"].split("mlflow-artifacts:/", 1)[-1].strip("/")
        for path in files:
            req = urllib.request.Request(
                f"{base}/api/2.0/mlflow-artifacts/artifacts/{art}/{urllib.parse.quote(path.name)}",
                data=path.read_bytes(),
                method="PUT",
            )
            urllib.request.urlopen(req, timeout=60).close()

        mlflow_api(base, "runs/update", {"run_id": run_id, "status": "FINISHED", "end_time": int(time.time() * 1000)})
        print(f"MLflow：已記錄到實驗「{experiment}」，run_id={run_id}")
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as err:
        print(f"注意：MLflow 記錄失敗（{err}），評測結果仍保存在本機檔案", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--base",
        default=os.environ.get("OPENWEBUI_URL", "http://localhost:8080"),
        help="Open WebUI 網址（也可用環境變數 OPENWEBUI_URL）",
    )
    ap.add_argument("--summary-out", metavar="JSON", help="另外把摘要寫到這裡，給 aip rag gate 讀")
    ap.add_argument("--model", help="模型 ID（用 --list-models 查）")
    ap.add_argument("--questions", default=str(HERE / "questions.jsonl"))
    ap.add_argument("--only", help="只跑這些題號，逗號分隔，例如 7,8")
    ap.add_argument(
        "--delay", type=float, default=7, help="每題間隔秒數（LiteLLM 額度規則每人每分鐘 10 次，預設 7 秒）"
    )
    ap.add_argument(
        "--tag",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="記錄這次的設定，例如 --tag battle=bc564a7a8263，可重複",
    )
    ap.add_argument("--rescore", metavar="CSV", help="用目前的規則重新評分舊結果，不呼叫模型")
    ap.add_argument(
        "--mlflow",
        metavar="URL",
        default=os.environ.get("MLFLOW_TRACKING_URI"),
        help="MLflow 網址，例如 http://127.0.0.1:5000；不給就不記錄（也可用環境變數 MLFLOW_TRACKING_URI）",
    )
    ap.add_argument("--experiment", default="rag-eval", help="MLflow 實驗名稱，預設 rag-eval")
    ap.add_argument("--list-models", action="store_true", help="列出可用的模型 ID")
    args = ap.parse_args()

    bad = [t for t in args.tag if "=" not in t]
    if bad:
        sys.exit(f"--tag 要寫成 KEY=VALUE：{bad}")
    meta = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "questions": Path(args.questions).name,
        "tags": dict(t.split("=", 1) for t in args.tag),
    }
    qs = load_questions(args.questions, args.only)

    if args.rescore:
        src = Path(args.rescore)
        answers = load_answers(src, qs)
        meta.update(model=None, rescored_from=src.name)
        stem = src.parent / f"{src.stem}-rescored"
        summary = report(qs, answers, stem, meta)
        if args.mlflow:
            mlflow_log(
                args.mlflow.rstrip("/"), args.experiment, summary, [stem.with_suffix(".csv"), stem.with_suffix(".json")]
            )
        return

    key = os.environ.get("OPENWEBUI_API_KEY")
    if not key:
        sys.exit("請先設定環境變數 OPENWEBUI_API_KEY")
    if args.list_models:
        for m in call(args.base, key, "/api/models")["data"]:
            print(f"{m['id']}\t{m.get('name', '')}")
        return
    if not args.model:
        sys.exit("請用 --model 指定模型 ID（先跑 --list-models 查）")

    meta["model"] = args.model
    # 先列一次模型：Open WebUI 會趁這時更新模型清單（stage 剛建立的 staging 模型才找得到），
    # 也順便確認模型存在，找不到就直接停，不要白跑每一題
    ids = [m["id"] for m in call(args.base, key, "/api/models")["data"]]
    if args.model not in ids:
        sys.exit(f"Open WebUI 找不到模型 {args.model}（這把金鑰看得到的有：{'、'.join(ids)}）")
    answers = ask_all(args, key, qs)
    safe_model = re.sub(r"[^\w.-]", "_", args.model)
    stem = HERE / "results" / f"{datetime.now():%Y%m%d-%H%M%S}-{safe_model}"
    summary = report(qs, answers, stem, meta)
    if args.mlflow:
        mlflow_log(
            args.mlflow.rstrip("/"), args.experiment, summary, [stem.with_suffix(".csv"), stem.with_suffix(".json")]
        )
    if args.summary_out:
        Path(args.summary_out).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
