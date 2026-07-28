"""简道云数据推送 Webhook 接收端。

核心约束：秒回 200（只做鉴权/结构校验/幂等入队），识别异步处理。
推送失败累积 100 条简道云会自动关闭推送功能，因此：
- 路径串不匹配 → 404（不暴露端点存在性）
- 非 data_create / 状态非待识别 / 无附件 → 200 ignored（不算推送失败）
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Request

from .config import FieldMap, Settings
from .models import STATUS_PENDING
from .worker import Worker

log = logging.getLogger("webhook")


def create_webhook_router(
    settings: Settings, fmap: FieldMap, worker: Worker
) -> APIRouter:
    router = APIRouter()

    @router.post("/webhook/jdy/{secret}")
    async def jdy_webhook(secret: str, request: Request):
        if not settings.webhook_secret_path or secret != settings.webhook_secret_path:
            return _not_found()
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"code": 0, "msg": "ignored: bad json"}

        op = payload.get("op")
        data = payload.get("data") or {}
        if op != "data_create":
            log.info("推送忽略: op=%s", op)
            return {"code": 0, "msg": f"ignored: op={op}"}

        data_id = data.get("_id")
        status_now = data.get(fmap.status)
        if status_now not in (None, "", STATUS_PENDING):
            log.info("推送忽略: 识别状态=%r data_id=%s", status_now, data_id)
            return {"code": 0, "msg": "ignored: status"}

        files = data.get(fmap.file)
        if isinstance(files, dict):
            files = [files]
        if not data_id or not files:
            log.info(
                "推送忽略: 无附件 data_id=%s 配置的附件字段=%s 载荷键=%s",
                data_id,
                fmap.file,
                sorted(data.keys()),
            )
            return {"code": 0, "msg": "ignored: no file"}
        first = files[0]
        url = first.get("url") if isinstance(first, dict) else None
        if not url:
            log.info("推送忽略: 附件无 url data_id=%s", data_id)
            return {"code": 0, "msg": "ignored: no url"}

        queued = await worker.submit(data_id, first.get("name", ""), url, len(files))
        log.info(
            "推送接收 data_id=%s file=%s queued=%s",
            data_id,
            first.get("name", ""),
            queued,
        )
        return {"code": 0, "data": {"queued": queued}}

    def _not_found():
        from fastapi import HTTPException

        raise HTTPException(status_code=404)

    return router
