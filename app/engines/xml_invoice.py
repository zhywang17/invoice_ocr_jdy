"""数电票 XML 交付件引擎：标签别名容错解析，合成视觉行后走统一提取管线。

数电票 XML 存在多个版本/厂商变体，这里不做 schema 强绑定：
标量字段按「标签别名表」全文搜第一个匹配；明细按「含项目名称子的重复节点」识别。
解析结果合成与 PDF 版式一致的视觉行（列 x 坐标用标准锚点），
使 extractor 对三种引擎只吃一种数据结构。遇到不认识的结构直接报错，
不猜测、不输出半成品。
"""

from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from ..models import RecognitionError
from .base import EngineResult, VLine

# 标量字段标签别名（小写、去命名空间后比较）
_SCALAR_ALIASES: dict[str, tuple[str, ...]] = {
    "invoice_number": ("invoicenum", "fphm", "发票号码", "invoicenumber"),
    "invoice_code": ("invoicecode", "fpdm", "发票代码"),
    "invoice_date": ("issuedate", "invoicuedate", "kprq", "开票日期", "invoicedate"),
    "invoice_type": (
        "invoicetype",
        "kindname",
        "发票种类",
        "发票类型",
        "invoicetypename",
    ),
    "buyer_name": ("buyername", "gmfmc", "购买方名称", "购方名称", "buyer"),
    "seller_name": ("sellername", "xsfmc", "销售方名称", "销方名称", "seller"),
    "total_amount": (
        "totaltaxfreeamount",
        "totalamount",
        "金额合计",
        "合计金额",
        "hjje",
    ),
    "total_tax": ("totaltax", "税额合计", "合计税额", "hjse"),
    "total_with_tax": ("totalwithtax", "jshj", "价税合计", "taxincludedamount"),
}

_ITEM_NAME_ALIASES = ("name", "itemname", "xmmc", "hwmc", "goodsname", "项目名称")
_ITEM_ALIASES: dict[str, tuple[str, ...]] = {
    "name": _ITEM_NAME_ALIASES,
    "spec": ("spec", "ggxh", "规格型号"),
    "unit": ("unit", "dw", "单位"),
    "quantity": ("quantity", "sl", "num", "数量"),
    "unit_price": ("unitprice", "dj", "price", "单价"),
    "amount": ("amount", "je", "金额"),
    "tax_rate": ("taxrate", "slv", "rate", "税率", "征收率"),
    "tax": ("tax", "se", "税额"),
}

# 明细列标准锚点（与数电票 PDF 版式一致，供 extractor 统一切列）
_CANON_X: dict[str, tuple[float, float]] = {
    "name": (45.0, 113.0),
    "spec": (119.0, 155.0),
    "unit": (190.0, 217.0),
    "quantity": (264.0, 291.0),
    "unit_price": (335.0, 362.0),
    "amount": (407.0, 434.0),
    "tax_rate": (446.0, 496.0),
    "tax": (551.0, 578.0),
}
_HEADER_LABELS = {
    "name": "项目名称",
    "spec": "规格型号",
    "unit": "单位",
    "quantity": "数量",
    "unit_price": "单价",
    "amount": "金额",
    "tax_rate": "税率/征收率",
    "tax": "税额",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].strip().lower()


def _norm_date(raw: str) -> str:
    """归一化为「YYYY年M月D日」，供 extractor 的日期正则识别。"""
    raw = raw.strip()
    m = re.match(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?$", raw)
    if m:
        return f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日"
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", raw)
    if m:
        return f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日"
    m = re.match(r"^(\d{4})(\d{2})(\d{2})$", raw)
    if m:
        return f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日"
    return raw


class XmlInvoiceEngine:
    name = "xml"

    async def recognize(self, file_path: Path) -> EngineResult:
        return await asyncio.to_thread(self._run, Path(file_path))

    def _run(self, path: Path) -> EngineResult:
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as e:
            raise RecognitionError(f"XML 解析失败: {e}") from e

        # 标量：全文搜第一个命中的别名
        scalars: dict[str, str] = {}
        for el in root.iter():
            text = (el.text or "").strip()
            if not text:
                continue
            tag = _local(el.tag)
            for field_name, aliases in _SCALAR_ALIASES.items():
                if field_name not in scalars and tag in aliases:
                    scalars[field_name] = text

        if "invoice_number" not in scalars:
            raise RecognitionError(
                "无法识别的 XML 结构（未找到发票号码），可能不是数电票交付件"
            )

        # 明细：含「项目名称」子节点的元素视为一条明细（取最内层，去重祖先）
        candidates = [
            el
            for el in root.iter()
            if any(_local(child.tag) in _ITEM_NAME_ALIASES for child in el)
        ]
        item_els = [
            el
            for el in candidates
            if not any(el is not other and el in other.iter() for other in candidates)
        ]

        vlines: list[VLine] = []
        y = 10.0

        def add_line(frags: list[tuple[str, float, float]]) -> None:
            nonlocal y
            vlines.append((y, frags))
            y += 10.0

        add_line([(scalars.get("invoice_type", "电子发票"), 45.0, 200.0)])
        add_line([(f"发票号码：{scalars['invoice_number']}", 45.0, 300.0)])
        if "invoice_code" in scalars:
            add_line([(f"发票代码：{scalars['invoice_code']}", 45.0, 300.0)])
        if "invoice_date" in scalars:
            add_line(
                [(f"开票日期：{_norm_date(scalars['invoice_date'])}", 45.0, 300.0)]
            )
        party = ""
        if scalars.get("buyer_name"):
            party += f"名称：{scalars['buyer_name']}"
        if scalars.get("seller_name"):
            party += f"名称：{scalars['seller_name']}"
        if party:
            add_line([(party, 45.0, 500.0)])

        # 明细表（含表头，列用标准锚点）
        if item_els:
            add_line([(_HEADER_LABELS[sem], *_CANON_X[sem]) for sem in _CANON_X])
            for el in item_els:
                row: dict[str, str] = {}
                for child in el:
                    tag = _local(child.tag)
                    for sem, aliases in _ITEM_ALIASES.items():
                        if sem not in row and tag in aliases:
                            row[sem] = (child.text or "").strip()
                add_line(
                    [
                        (row.get(sem, ""), *_CANON_X[sem])
                        for sem in _CANON_X
                        if row.get(sem)
                    ]
                )

        if scalars.get("total_amount") and scalars.get("total_tax"):
            add_line(
                [
                    (
                        f"合计¥{scalars['total_amount']}¥{scalars['total_tax']}",
                        45.0,
                        300.0,
                    )
                ]
            )
        if scalars.get("total_with_tax"):
            add_line(
                [(f"价税合计（大写）（小写）¥{scalars['total_with_tax']}", 45.0, 400.0)]
            )

        return EngineResult(
            text="\n".join("".join(f[0] for f in frags) for _, frags in vlines),
            vlines=vlines,
            engine=self.name,
        )
