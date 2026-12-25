"""
Open WebUI 的 REST API（0.11.4）：知識庫、檔案、模型。

金鑰用 sk- 開頭的 API key，API 金鑰端點限制要允許
/api/v1/files、/api/v1/knowledge、/api/v1/models。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import requests

from ..config import AipError

__all__ = ["OpenWebUI"]

DEFAULT_URL = "http://localhost:8080"


class OpenWebUI:
    def __init__(self, base: str | None = None, key: str | None = None, timeout: float = 600):
        """
        Args:
            base: Open WebUI 網址，預設讀環境變數 OPENWEBUI_URL
            key: API key，預設讀環境變數 OPENWEBUI_API_KEY
            timeout: 每個請求的逾時秒數；上傳會等處理完才回應，所以給長一點
        """
        self.base = (base or os.environ.get("OPENWEBUI_URL") or DEFAULT_URL).rstrip("/")
        key = key or os.environ.get("OPENWEBUI_API_KEY")
        if not key:
            raise AipError("請設定環境變數 OPENWEBUI_API_KEY（Open WebUI 的 sk- 金鑰）")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {key}"

    def _request(self, method: str, path: str, missing: tuple[int, ...] = (), **kwargs):
        """
        送出請求並解析 JSON，失敗就丟 AipError。

        Args:
            method: HTTP 方法
            path: /api/... 開頭的路徑
            missing: 這些狀態碼代表「不存在」，回傳 None 而不是失敗
            **kwargs: 傳給 requests 的參數

        Returns:
            解析後的 JSON；狀態碼在 missing 裡就是 None
        """
        try:
            resp = self.session.request(method, self.base + path, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise AipError(f"連不上 Open WebUI（{self.base}）：{exc}")
        if resp.status_code in missing:
            return None
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail")
            except ValueError:
                detail = resp.text[:200]
            raise AipError(f"Open WebUI {method} {path} 失敗（HTTP {resp.status_code}）：{detail}")
        return resp.json() if resp.content else None

    # ------------------------------------------------------------ 知識庫

    def create_knowledge(self, name: str, description: str) -> dict:
        """
        建立空的知識庫（只有建立者看得到）。

        Args:
            name: 名稱
            description: 說明

        Returns:
            知識庫，含 id
        """
        return self._request("POST", "/api/v1/knowledge/create",
                             json={"name": name, "description": description})

    def get_knowledge(self, kid: str) -> dict | None:
        """
        讀一個知識庫。

        Args:
            kid: 知識庫 ID

        Returns:
            知識庫；不存在就是 None
        """
        return self._request("GET", f"/api/v1/knowledge/{kid}", missing=(404,))

    def copy_access(self, src_kid: str, dst_kid: str) -> int:
        """
        把一個知識庫的存取權限複製到另一個，使用者才能透過模型讀到新知識庫。

        Args:
            src_kid: 來源知識庫 ID
            dst_kid: 目標知識庫 ID

        Returns:
            複製了幾條權限；來源不存在就是 0
        """
        src = self.get_knowledge(src_kid)
        if not src:
            return 0
        grants = [{k: g[k] for k in ("principal_type", "principal_id", "permission")}
                  for g in src.get("access_grants") or []]
        self._request("POST", f"/api/v1/knowledge/{dst_kid}/access/update",
                      json={"access_grants": grants})
        return len(grants)

    def count_files(self, kid: str) -> int:
        """
        知識庫裡有幾個檔案。

        Args:
            kid: 知識庫 ID

        Returns:
            檔案數
        """
        data = self._request("GET", f"/api/v1/knowledge/{kid}/files", params={"page": 1})
        if "total" in data:
            return int(data["total"])
        # 舊版沒有 total，只好一頁一頁數
        count, page = 0, 1
        while data.get("items"):
            count += len(data["items"])
            page += 1
            data = self._request("GET", f"/api/v1/knowledge/{kid}/files", params={"page": page})
        return count

    def list_files(self, kid: str) -> list[dict]:
        """
        列出知識庫裡所有檔案。

        Args:
            kid: 知識庫 ID

        Returns:
            檔案清單，每項有 filename 與 meta（含 size）
        """
        files, page = [], 1
        while True:
            # limit 只對管理員有效，其他人固定每頁 30 個
            data = self._request("GET", f"/api/v1/knowledge/{kid}/files",
                                 params={"page": page, "limit": 500})
            items = data.get("items") or []
            files += items
            total = data.get("total")
            # 沒有下一頁，或已經拿滿 total，就停（避免 API 忽略 page 時無限迴圈）
            if not items or (total is not None and len(files) >= int(total)):
                return files
            page += 1

    def add_file(self, kid: str, fid: str) -> None:
        """
        把已經上傳過的檔案加進知識庫。省掉上傳、解析與檔案本身的 embedding，
        但寫進知識庫時還是會再算一次 embedding。

        Args:
            kid: 知識庫 ID
            fid: 檔案 ID
        """
        self._request("POST", f"/api/v1/knowledge/{kid}/file/add", json={"file_id": fid})

    def delete_knowledge(self, kid: str) -> None:
        """
        刪除知識庫與它的向量資料，並從所有模型上拿掉。檔案本身不會刪，要另外呼叫 delete_file。

        Args:
            kid: 知識庫 ID
        """
        self._request("DELETE", f"/api/v1/knowledge/{kid}/delete", missing=(404,))

    # ------------------------------------------------------------ 檔案

    def upload(self, path: Path, kid: str) -> str:
        """
        上傳一個檔案並加進知識庫。等處理完才回應，但處理失敗也會回 200，要另外查狀態。

        Args:
            path: 本機檔案
            kid: 知識庫 ID

        Returns:
            檔案 ID
        """
        with path.open("rb") as f:
            data = self._request(
                "POST", "/api/v1/files/",
                params={"process": "true", "process_in_background": "false"},
                files={"file": (path.name, f, "text/markdown")},
                data={"metadata": json.dumps({"knowledge_id": kid})},
            )
        return data["id"]

    def file_status(self, fid: str) -> tuple[str, str | None]:
        """
        檔案的處理狀態。

        Args:
            fid: 檔案 ID

        Returns:
            (pending / processing / completed / failed, 失敗原因)
        """
        status = self._request("GET", f"/api/v1/files/{fid}/process/status")["status"]
        if status != "failed":
            return status, None
        data = self._request("GET", f"/api/v1/files/{fid}")   # 失敗原因只在檔案本身
        return status, (data.get("data") or {}).get("error")

    def delete_file(self, fid: str) -> None:
        """
        刪除檔案，連同它在所有知識庫裡的向量資料。已經不存在就略過。

        Args:
            fid: 檔案 ID
        """
        self._request("DELETE", f"/api/v1/files/{fid}", missing=(404,))

    # ------------------------------------------------------------ 模型

    def get_model(self, mid: str) -> dict | None:
        """
        讀一個工作區模型的完整設定。

        Args:
            mid: 模型 ID

        Returns:
            模型；不存在就是 None
        """
        return self._request("GET", "/api/v1/models/model", params={"id": mid}, missing=(404,))

    def save_model(self, model: dict) -> None:
        """
        模型不存在就建立，存在就更新。

        不送 access_grants：更新時保留原本的分享設定，新建立的模型只有建立者看得到。

        Args:
            model: 至少要有 id、name、meta、params
        """
        meta = dict(model.get("meta") or {})
        meta.pop("chat_variables_schema", None)   # GET 時才動態加上的欄位，不要存回去
        body = {
            "id": model["id"],
            "base_model_id": model.get("base_model_id"),
            "name": model["name"],
            "meta": meta,
            "params": model.get("params") or {},
            "is_active": model.get("is_active", True),
        }
        exists = self.get_model(model["id"]) is not None
        path = "/api/v1/models/model/update" if exists else "/api/v1/models/create"
        self._request("POST", path, json=body)
