"""平台維運 MCP 伺服器（唯讀）。

讓 Open WebUI 裡的模型查詢評估結果（MLflow）、排程執行狀態（Airflow）、
模型用量與服務健康狀態（Prometheus）。只提供查詢；會改動系統的工具
（例如觸發 DAG）留到資安階段再加，見 docs/adr/0008。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse

MLFLOW_URL = os.environ.get("MLFLOW_URL", "http://mlflow:5000")
AIRFLOW_URL = os.environ.get("AIRFLOW_URL", "http://airflow-apiserver:8080")
AIRFLOW_USER = os.environ.get("AIRFLOW_USER", "ops-mcp")
AIRFLOW_PASSWORDS_FILE = os.environ.get("AIRFLOW_PASSWORDS_FILE", "/airflow-auth/passwords.json")
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
# Open WebUI 從 compose 內部網路以 http://ops-mcp:8000 呼叫；其他 Host 一律拒絕
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "ops-mcp:8000,localhost:8000,127.0.0.1:8000").split(",")

EVAL_EXPERIMENT = "model-eval"
TIMEOUT = httpx.Timeout(15.0)
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

server = MCPServer(
    name="ai-spark-ops",
    instructions=(
        "查詢 RTX Spark AI 平台的維運資訊：模型評估結果、Airflow 排程執行狀態、模型用量、服務健康狀態。"
        "所有工具都是唯讀的，不能觸發或修改任何東西。"
    ),
)


async def _request(service: str, method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            return await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise ToolError(f"{service} 連線失敗：{exc!r}") from exc


def _json(service: str, response: httpx.Response) -> Any:
    if response.is_error:
        raise ToolError(f"{service} 回應 HTTP {response.status_code}：{response.text[:300]}")
    return response.json()


def _ms_to_iso(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="seconds") if ms else None


# ---------- MLflow：模型評估 ----------


def _run_summary(run: dict[str, Any]) -> dict[str, Any]:
    info, data = run["info"], run.get("data", {})
    return {
        "run_id": info["run_id"],
        "name": info.get("run_name"),
        "status": info.get("status"),
        "start_time": _ms_to_iso(info.get("start_time")),
        "params": {p["key"]: p["value"] for p in data.get("params", [])},
        "metrics": {m["key"]: round(m["value"], 4) for m in data.get("metrics", [])},
    }


@server.tool(annotations=READ_ONLY)
async def list_eval_runs(limit: int = 5) -> dict[str, Any]:
    """列出最近幾次模型評估（MLflow 的 model-eval 實驗），由新到舊。

    每筆包含模型名稱、recipe、整體通過率（pass_rate）、各類別通過率（pass_rate_<類別>）、
    平均延遲與輸出速度。limit 為筆數，1～20。
    """
    limit = max(1, min(limit, 20))
    response = await _request(
        "MLflow",
        "GET",
        f"{MLFLOW_URL}/api/2.0/mlflow/experiments/get-by-name",
        params={"experiment_name": EVAL_EXPERIMENT},
    )
    if response.status_code == 404:
        return {"runs": [], "note": "還沒有任何評估紀錄"}
    experiment_id = _json("MLflow", response)["experiment"]["experiment_id"]
    data = _json(
        "MLflow",
        await _request(
            "MLflow",
            "POST",
            f"{MLFLOW_URL}/api/2.0/mlflow/runs/search",
            json={"experiment_ids": [experiment_id], "max_results": limit, "order_by": ["attributes.start_time DESC"]},
        ),
    )
    return {"runs": [_run_summary(run) for run in data.get("runs", [])]}


@server.tool(annotations=READ_ONLY)
async def get_eval_run(run_id: str) -> dict[str, Any]:
    """查看單次模型評估的細節：指標，以及沒通過的題目和原因（回答內容只取前 300 字）。

    run_id 從 list_eval_runs 取得。
    """
    run = _json(
        "MLflow",
        await _request("MLflow", "GET", f"{MLFLOW_URL}/api/2.0/mlflow/runs/get", params={"run_id": run_id}),
    )["run"]
    summary = _run_summary(run)
    # --serve-artifacts 模式下 artifact_uri 為 mlflow-artifacts:/<實驗>/<run>/artifacts
    artifact_root = run["info"].get("artifact_uri", "").removeprefix("mlflow-artifacts:/")
    response = await _request(
        "MLflow", "GET", f"{MLFLOW_URL}/api/2.0/mlflow-artifacts/artifacts/{artifact_root}/results.json"
    )
    if response.status_code == 404:
        summary["failed"] = None
        summary["note"] = "這次評估沒有 results.json"
        return summary
    results = _json("MLflow", response)["results"]
    summary["total"] = len(results)
    summary["failed"] = [
        {
            "id": r["id"],
            "category": r["category"],
            "problems": r["problems"],
            "seconds": r["seconds"],
            "content": (r.get("content") or "")[:300],
        }
        for r in results
        if not r["passed"]
    ]
    return summary


# ---------- Airflow：排程執行狀態 ----------

_airflow_token: str | None = None


async def _airflow_login() -> str:
    try:
        with open(AIRFLOW_PASSWORDS_FILE, encoding="utf-8") as f:
            password = json.load(f)[AIRFLOW_USER]
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise ToolError(
            f"讀不到 Airflow 帳號 {AIRFLOW_USER} 的密碼（{AIRFLOW_PASSWORDS_FILE}）。"
            "請確認 SIMPLE_AUTH_MANAGER_USERS 有這個帳號，且 api-server 已重新啟動過。"
        ) from exc
    data = _json(
        "Airflow",
        await _request(
            "Airflow", "POST", f"{AIRFLOW_URL}/auth/token", json={"username": AIRFLOW_USER, "password": password}
        ),
    )
    return data["access_token"]


async def _airflow_get(path: str, params: dict[str, Any] | None = None) -> Any:
    """以唯讀（viewer）帳號呼叫 Airflow REST API；權杖過期時重新登入一次。"""
    global _airflow_token
    for attempt in range(2):
        if _airflow_token is None:
            _airflow_token = await _airflow_login()
        response = await _request(
            "Airflow",
            "GET",
            f"{AIRFLOW_URL}/api/v2{path}",
            params=params,
            headers={"Authorization": f"Bearer {_airflow_token}"},
        )
        if response.status_code == 401 and attempt == 0:
            _airflow_token = None
            continue
        return _json("Airflow", response)
    raise ToolError("Airflow 登入失敗")


@server.tool(annotations=READ_ONLY)
async def list_dag_runs(dag_id: str = "", state: str = "", limit: int = 10) -> dict[str, Any]:
    """列出 Airflow 最近的 DAG 執行紀錄，由新到舊。

    dag_id 留空代表全部 DAG（目前有 model_eval）；state 可填 queued、running、success、failed，
    留空代表全部；limit 為筆數，1～50。
    """
    params: dict[str, Any] = {"order_by": "-run_after", "limit": max(1, min(limit, 50))}
    if state:
        params["state"] = state
    data = await _airflow_get(f"/dags/{dag_id or '~'}/dagRuns", params)
    keys = ("dag_id", "dag_run_id", "state", "run_type", "run_after", "start_date", "end_date")
    return {
        "total": data.get("total_entries"),
        "dag_runs": [{k: run.get(k) for k in keys} for run in data.get("dag_runs", [])],
    }


@server.tool(annotations=READ_ONLY)
async def get_dag_run_tasks(dag_id: str, dag_run_id: str) -> dict[str, Any]:
    """查看某次 DAG 執行裡每個任務的狀態、嘗試次數與耗時。dag_run_id 從 list_dag_runs 取得。"""
    data = await _airflow_get(f"/dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances")
    keys = ("task_id", "state", "try_number", "start_date", "end_date", "duration")
    return {"tasks": [{k: ti.get(k) for k in keys} for ti in data.get("task_instances", [])]}


# ---------- Prometheus：用量與健康狀態 ----------


async def _prom(query: str) -> list[dict[str, Any]]:
    data = _json(
        "Prometheus",
        await _request("Prometheus", "GET", f"{PROMETHEUS_URL}/api/v1/query", params={"query": query}),
    )
    return data["data"]["result"]


def _by_label(results: list[dict[str, Any]], label: str) -> dict[str, float]:
    return {r["metric"].get(label) or "(未標示)": round(float(r["value"][1]), 2) for r in results}


async def _scalar(query: str) -> float | None:
    results = await _prom(query)
    return round(float(results[0]["value"][1]), 4) if results else None


@server.tool(annotations=READ_ONLY)
async def llm_usage(hours: int = 24) -> dict[str, Any]:
    """統計最近幾小時透過 LiteLLM 的模型用量：依模型、依 API 金鑰別名的請求數與 token 數，以及失敗請求數。

    hours 為統計區間，1～720（30 天）。數字來自 Prometheus，LiteLLM 重啟或資料保留期限外的部分不會計入。
    """
    window = f"{max(1, min(hours, 720))}h"

    # increase() 會外插，結果帶小數；計數類取整數比較好讀
    async def total(metric: str, label: str) -> dict[str, int]:
        results = await _prom(f"sum by ({label}) (increase({metric}[{window}]))")
        return {k: round(v) for k, v in _by_label(results, label).items()}

    return {
        "window": window,
        "requests_by_model": await total("litellm_requests_metric_total", "model"),
        "tokens_by_model": await total("litellm_total_tokens_metric_total", "model"),
        "input_tokens_by_model": await total("litellm_input_tokens_metric_total", "model"),
        "output_tokens_by_model": await total("litellm_output_tokens_metric_total", "model"),
        "tokens_by_key": await total("litellm_total_tokens_metric_total", "api_key_alias"),
        "failed_requests": round(
            await _scalar(f"sum(increase(litellm_proxy_failed_requests_metric_total[{window}]))") or 0
        ),
    }


@server.tool(annotations=READ_ONLY)
async def service_health() -> dict[str, Any]:
    """查看平台目前的健康狀態：Prometheus 監控目標是否在線，以及 Windows 端 llama-server 的處理中／排隊請求、
    最近的輸出速度與 MTP 推測解碼接受率（最近 1 小時）。"""
    accepted = await _scalar("sum(increase(llamacpp:spec_decode_num_accepted_tokens_total[1h]))")
    drafted = await _scalar("sum(increase(llamacpp:spec_decode_num_draft_tokens_total[1h]))")
    return {
        "targets_up": {job: value == 1 for job, value in _by_label(await _prom("up"), "job").items()},
        "llama_cpp": {
            "requests_processing": await _scalar("sum(llamacpp:requests_processing)"),
            "requests_deferred": await _scalar("sum(llamacpp:requests_deferred)"),
            "output_tokens_per_second": await _scalar("max(llamacpp:predicted_tokens_seconds)"),
            "mtp_acceptance_rate_1h": round(accepted / drafted, 3) if accepted is not None and drafted else None,
        },
    }


@server.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    server.run(
        "streamable-http",
        host="0.0.0.0",
        port=8000,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=ALLOWED_HOSTS),
    )
