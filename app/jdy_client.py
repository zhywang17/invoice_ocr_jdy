"""简道云 Open API v5 客户端 + 回写报文组装。

已核实要点（2026-07，官方文档）：
- 鉴权头 Authorization: Bearer {API_KEY}；全站 HTTPS + JSON
- 修改单条：POST /api/v5/app/entry/data/update，body 含 app_id/entry_id/data_id/data
- data 格式 {widget_id: {"value": ...}}；日期时间为 ISO8601 字符串；数字为 number
- 子表单整体写入（不传行 _id 会整体替换）——本服务只在子表单为空时写入，重识别先读后覆盖
- 限流：全局 50rps、单接口 20rps；429/8303/8304 可等 1s 重试
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

import httpx

from .config import FieldMap, Settings
from .models import InvoiceData, RetryableError

log = logging.getLogger("jdy")


class JdyError(Exception):
    """简道云业务错误（非限流，重试无意义：Key 无效、权限不足等）。"""

    def __init__(self, code: int | None, msg: str):
        super().__init__(f"简道云API错误 code={code} msg={msg}")
        self.code = code
        self.msg = msg


def _iso_date(d: date) -> str:
    return f"{d.isoformat()}T00:00:00.000Z"


def build_data_body(
    inv: InvoiceData | None, fmap: FieldMap, status: str, remark: str
) -> dict:
    """把识别结果组装成简道云 data 报文。inv 为 None 时仅回写状态与备注。"""
    body: dict = {
        fmap.status: {"value": status},
        fmap.remark: {"value": remark},
    }
    if inv is None:
        return body

    def put(widget: str, value) -> None:
        if widget and value not in (None, ""):
            body[widget] = {"value": value}

    put(fmap.invoice_type, inv.invoice_type)
    put(fmap.invoice_number, inv.invoice_number)
    put(fmap.invoice_code, inv.invoice_code)
    if fmap.invoice_date and inv.invoice_date:
        body[fmap.invoice_date] = {"value": _iso_date(inv.invoice_date)}
    put(fmap.buyer_name, inv.buyer_name)
    put(fmap.seller_name, inv.seller_name)
    if fmap.total_amount and inv.total_amount is not None:
        body[fmap.total_amount] = {"value": float(inv.total_amount)}
    put(fmap.tax_rate, inv.tax_rate)  # 多税率时为空字符串 -> 不写
    if fmap.total_tax and inv.total_tax is not None:
        body[fmap.total_tax] = {"value": float(inv.total_tax)}
    if fmap.total_with_tax and inv.total_with_tax is not None:
        body[fmap.total_with_tax] = {"value": float(inv.total_with_tax)}
    put(fmap.total_with_tax_cn, inv.total_with_tax_cn)

    sub = fmap.subform()
    if sub and inv.items:
        sub_widget, child_map = sub
        rows = []
        for it in inv.items:
            row: dict = {}
            for sem, widget in child_map.items():
                v = getattr(it, sem, None)
                if v is None or v == "":
                    continue
                row[widget] = {"value": float(v) if isinstance(v, Decimal) else v}
            if row:
                rows.append(row)
        if rows:
            body[sub_widget] = {"value": rows}
    return body


class JdyClient:
    def __init__(self, settings: Settings):
        self._s = settings
        self._client = httpx.AsyncClient(
            base_url=settings.jdy_base_url,
            timeout=settings.jdy_timeout,
            headers={
                "Authorization": f"Bearer {settings.jdy_api_key}",
                "Content-Type": "application/json",
            },
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, payload: dict) -> dict:
        try:
            resp = await self._client.post(path, json=payload)
        except httpx.HTTPError as e:
            raise RetryableError(f"简道云API网络错误: {e}") from e
        if resp.status_code == 429 or resp.status_code >= 500:
            raise RetryableError(f"简道云API暂时不可用: HTTP {resp.status_code}")
        if resp.status_code >= 400:
            code, msg = None, resp.text[:200]
            try:
                body = resp.json()
                code, msg = body.get("code"), body.get("msg")
            except ValueError:
                pass
            if code in (8303, 8304):  # 频率超限，可重试
                raise RetryableError(f"简道云限流(code={code})")
            raise JdyError(code, str(msg))
        return resp.json()

    async def update_record(self, data_id: str, data: dict) -> dict:
        return await self._post(
            "/api/v5/app/entry/data/update",
            {
                "app_id": self._s.jdy_app_id,
                "entry_id": self._s.jdy_entry_id,
                "data_id": data_id,
                "data": data,
            },
        )

    async def get_record(self, data_id: str) -> dict:
        return await self._post(
            "/api/v5/app/entry/data/get",
            {
                "app_id": self._s.jdy_app_id,
                "entry_id": self._s.jdy_entry_id,
                "data_id": data_id,
            },
        )
