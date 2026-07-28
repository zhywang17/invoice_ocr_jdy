"""数据模型与共享异常。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field

# 识别状态（必须与简道云「识别状态」下拉框选项完全一致）
STATUS_PENDING = "待识别"
STATUS_PROCESSING = "识别中"
STATUS_OK = "识别成功"
STATUS_WARN = "识别异常"
STATUS_FAIL = "识别失败"
STATUS_UNSUPPORTED = "不支持的格式"


class InvoiceItem(BaseModel):
    """发票明细行。"""

    name: str = ""
    spec: str = ""
    unit: str = ""
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None
    tax_rate: str = ""
    tax: Decimal | None = None


class InvoiceData(BaseModel):
    """一张发票的结构化结果。"""

    invoice_type: str = ""
    invoice_number: str = ""
    invoice_code: str = ""
    invoice_date: date | None = None
    buyer_name: str = ""
    seller_name: str = ""
    total_amount: Decimal | None = None
    total_tax: Decimal | None = None
    total_with_tax: Decimal | None = None
    total_with_tax_cn: str = ""
    tax_rate: str = ""  # 单一税率；多税率留空且 multi_rate=True
    multi_rate: bool = False
    items: list[InvoiceItem] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)  # 校验/提取问题（非空 -> 识别异常）
    engine: str = ""


class UnsupportedFormatError(Exception):
    """文件格式不支持（OFD/未知格式）。"""


class NoTextLayerError(Exception):
    """PDF 无文本层（疑似扫描件），需走 OCR。"""


class RecognitionError(Exception):
    """不可重试的识别失败（文件本身问题：损坏、非发票等）。"""


class RetryableError(Exception):
    """可重试的错误（网络、限流、下游 5xx）。"""
