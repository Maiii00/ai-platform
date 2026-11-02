"""
Ollama 的 HTTP 客戶端。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import requests

__all__ = ["OllamaClient", "OllamaError", "parse_parameters"]


def _scalar(raw: str) -> Any:
    """
    把一個參數值從文字轉成對應的型別。

    Args:
        raw: 例如 '"<end_of_turn>"'、'0.95'、'64'

    Returns:
        字串、數字或布林值
    """
    if raw.startswith('"'):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw.strip('"')
    if raw in ("true", "false"):
        return raw == "true"
    for cast in (int, float):
        try:
            return cast(raw)
        except ValueError:
            pass
    return raw


def parse_parameters(text: str | dict | None) -> dict[str, Any]:
    """
    把 /api/show 回傳的 parameters 文字轉成 /api/create 要的字典。

    Args:
        text: 例如 'stop  "<end_of_turn>"\\ntemperature  1'

    Returns:
        例如 {"stop": ["<end_of_turn>"], "temperature": 1}
    """
    # show 回傳的是一行一個「名稱  值」的文字，create 要的卻是字典。
    # stop 可以出現很多次，所以收成清單。
    if isinstance(text, dict):
        return text
    result: dict[str, Any] = {}
    for line in (text or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        key, raw = parts
        value = _scalar(raw.strip())
        if key == "stop":
            result.setdefault("stop", []).append(value)
        else:
            result[key] = value
    return result


class OllamaError(Exception):
    pass


class OllamaClient:
    def __init__(self, base_url: str, timeout: int = 600):
        """
        建立客戶端。

        Args:
            base_url: Ollama 位址，例如 http://ollama:11434
            timeout: 上傳、建立模型這類慢操作的逾時秒數
        """
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    # ---------------------------------------------------------------- 基本

    def _post(self, path: str, payload: dict) -> requests.Response:
        """
        送 POST，狀態碼 >= 400 就丟 OllamaError。

        Args:
            path: API 路徑，例如 /api/chat
            payload: JSON 內容

        Returns:
            requests 的回應
        """
        resp = requests.post(f"{self.base}{path}", json=payload, timeout=self.timeout)
        if resp.status_code >= 400:
            raise OllamaError(f"POST {path} 回 {resp.status_code}：{resp.text[:400]}")
        return resp

    def tags(self) -> list[dict]:
        """
        列出 Ollama 裡所有模型。

        Returns:
            /api/tags 回傳的模型清單
        """
        resp = requests.get(f"{self.base}/api/tags", timeout=30)
        if resp.status_code >= 400:
            raise OllamaError(f"GET /api/tags 回 {resp.status_code}：{resp.text[:200]}")
        return resp.json().get("models", [])

    def show(self, model: str) -> dict[str, Any] | None:
        """
        取既有模型的設定。

        Args:
            model: 模型名稱含 tag，例如 gemma3-sdxl:latest

        Returns:
            模型設定；不存在就回 None（第一次上架時就是這樣）
        """
        resp = requests.post(f"{self.base}/api/show", json={"model": model},
                             timeout=self.timeout)
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise OllamaError(f"POST /api/show 回 {resp.status_code}：{resp.text[:300]}")
        return resp.json()

    # ---------------------------------------------------------------- blob

    @staticmethod
    def file_digest(path: Path) -> str:
        """
        算檔案的 SHA-256，格式是 Ollama 要的 sha256:...

        Args:
            path: 要算的檔案

        Returns:
            "sha256:<hex>"
        """
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return f"sha256:{digest.hexdigest()}"

    def blob_exists(self, digest: str) -> bool:
        """
        檢查這個 blob 是否已經在 Ollama 裡。

        Args:
            digest: "sha256:..."

        Returns:
            存在就是 True
        """
        resp = requests.head(f"{self.base}/api/blobs/{digest}", timeout=60)
        return resp.status_code == 200

    def push_blob(self, path: Path, digest: str) -> None:
        """
        把檔案串流上傳成 blob，不會整個讀進記憶體；失敗丟 OllamaError。

        Args:
            path: GGUF 檔
            digest: 這個檔案的 sha256
        """
        with open(path, "rb") as handle:
            resp = requests.post(
                f"{self.base}/api/blobs/{digest}",
                data=handle,
                headers={"Content-Type": "application/octet-stream"},
                timeout=self.timeout,
            )
        if resp.status_code >= 400:
            raise OllamaError(f"上傳 blob 失敗（{resp.status_code}）：{resp.text[:300]}")

    # ---------------------------------------------------------------- 模型

    def create(self, model: str, files: dict[str, str], **fields) -> None:
        """
        用已上傳的 blob 建立模型，失敗丟 OllamaError。

        Args:
            model: 要建立的名稱，例如 gemma3-sdxl:v3
            files: {檔名: "sha256:..."}
            **fields: template、system、parameters 等額外欄位
        """
        # fields 用來沿用既有模型的 template / system / parameters，
        # 不這樣做的話，每次重訓都要重新對一次 gemma-3 的對話模板。
        payload: dict[str, Any] = {"model": model, "files": files}
        for key, value in fields.items():
            if value:
                payload[key] = value

        resp = self._post("/api/create", payload)
        # 回應是 NDJSON 串流，逐行檢查有沒有 error
        for line in resp.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "error" in event:
                raise OllamaError(f"建立 {model} 失敗：{event['error']}")

    def copy(self, source: str, destination: str) -> None:
        """
        讓 destination 指向 source 的同一份權重，失敗丟 OllamaError。

        Args:
            source: 來源，例如 gemma3-sdxl:v3
            destination: 目標，例如 gemma3-sdxl:latest
        """
        # 不會複製實體檔案，所以切換 :latest 是秒切。
        resp = requests.post(f"{self.base}/api/copy",
                             json={"source": source, "destination": destination},
                             timeout=60)
        if resp.status_code >= 400:
            raise OllamaError(
                f"複製 {source} → {destination} 失敗（{resp.status_code}）：{resp.text[:300]}")

    def delete(self, model: str) -> None:
        """
        刪除模型，不檢查結果。

        Args:
            model: 模型名稱含 tag
        """
        requests.delete(f"{self.base}/api/delete", json={"model": model}, timeout=60)

    def chat(self, model: str, content: str) -> str:
        """
        送一句話給指定的 tag，失敗丟 OllamaError。

        Args:
            model: 模型名稱含 tag
            content: user 訊息

        Returns:
            模型的回應文字
        """
        resp = self._post("/api/chat", {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "stream": False,
        })
        data = resp.json()
        try:
            return data["message"]["content"]
        except (KeyError, TypeError):
            raise OllamaError(f"回應結構不對：{json.dumps(data, ensure_ascii=False)[:300]}")

    # ---------------------------------------------------------------- 版本

    def versions(self, model: str) -> list[int]:
        """
        列出 <model>:vN 的所有 N。

        Args:
            model: 不含 tag 的模型名稱

        Returns:
            版本號，由小到大
        """
        prefix = f"{model}:v"
        found = []
        for entry in self.tags():
            name = entry.get("name") or entry.get("model") or ""
            if name.startswith(prefix):
                suffix = name[len(prefix):]
                if suffix.isdigit():
                    found.append(int(suffix))
        return sorted(found)

    def tag_of_latest(self, model: str) -> str | None:
        """
        查 :latest 目前指向哪一個 :vN。

        Args:
            model: 不含 tag 的模型名稱

        Returns:
            例如 "gemma3-sdxl:v2"；沒有 :latest 或對不到就回 None
        """
        # :latest 和它指向的 :vN 會有相同的 digest，用這點反查。
        entries = {}
        for entry in self.tags():
            name = entry.get("name") or entry.get("model") or ""
            entries[name] = entry.get("digest")

        latest_digest = entries.get(f"{model}:latest")
        if not latest_digest:
            return None
        for version in self.versions(model):
            if entries.get(f"{model}:v{version}") == latest_digest:
                return f"{model}:v{version}"
        return None
