"""模型與知識庫的綁定：找出、替換、切換正式模型上的知識庫。"""

from __future__ import annotations

import logging

from ..config import AipError
from . import versions
from .config import KnowledgeBase
from .openwebui import OpenWebUI

log = logging.getLogger(__name__)


def is_ours(item: dict, kb: KnowledgeBase) -> bool:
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


def swap_knowledge(items: list | None, kb: KnowledgeBase, record: dict) -> list:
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
        if isinstance(item, dict) and is_ours(item, kb):
            if not placed:  # 放在原本的位置，順序不變
                result.append(new)
                placed = True
            continue
        result.append(item)
    return result if placed else [*result, new]


def production(client: OpenWebUI, kb: KnowledgeBase) -> dict:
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


def switch(kb: KnowledgeBase, record: dict, action: str) -> None:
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
    prod = production(client, kb)
    meta = dict(prod.get("meta") or {})
    before = [x["name"] for x in meta.get("knowledge") or [] if isinstance(x, dict) and is_ours(x, kb)]
    meta["knowledge"] = swap_knowledge(meta.get("knowledge"), kb, record)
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
    log.info(
        f"[完成] {kb.model}（{prod['name']}）→ 「{record['knowledge_name']}」（原本是 {'、'.join(before) or '無'}）"
    )
