"""真实样票回归测试。

样票 PDF 与期望值（tests/samples/，含真实发票信息）不入库：
- 样票放 tests/samples/*.pdf
- 期望值放 tests/samples/expected.json（cases: 标量断言；detail: 明细行断言）
两者缺失时自动跳过，CI/开源环境不受影响。
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.engines.pdf_text import PdfTextEngine
from app.extractor import extract

SAMPLES = Path(__file__).parent / "samples"
_EXPECTED_FILE = SAMPLES / "expected.json"
_EXPECTED: dict = (
    json.loads(_EXPECTED_FILE.read_text(encoding="utf-8"))
    if _EXPECTED_FILE.exists()
    else {}
)
_CASES: dict = _EXPECTED.get("cases", {})

pytestmark = pytest.mark.skipif(not _CASES, reason="无样票/期望值文件")


@pytest.mark.parametrize("filename", sorted(_CASES))
async def test_sample(filename: str):
    path = SAMPLES / filename
    if not path.exists():
        pytest.skip(f"样票缺失: {filename}")
    expected = _CASES[filename]
    result = await PdfTextEngine().recognize(path)
    inv = extract(result)

    assert inv.invoice_number == expected["invoice_number"]
    assert str(inv.invoice_date) == expected["invoice_date"]
    assert inv.buyer_name == expected["buyer"]
    assert inv.seller_name == expected["seller"]
    assert inv.total_amount == Decimal(expected["total_amount"])
    assert inv.total_tax == Decimal(expected["total_tax"])
    assert inv.total_with_tax == Decimal(expected["total_with_tax"])
    assert inv.tax_rate == expected["tax_rate"]
    assert inv.multi_rate is False
    assert len(inv.items) == expected["n_items"]
    assert inv.issues == [], f"校验异常: {inv.issues}"


async def test_multi_line_item_detail():
    """多行明细样票：验证跨行合并、红字负数、规格/单位/数量列切分。"""
    detail = _EXPECTED.get("detail")
    if not detail:
        pytest.skip("无明细期望值")
    path = SAMPLES / detail["filename"]
    if not path.exists():
        pytest.skip("样票缺失")
    inv = extract(await PdfTextEngine().recognize(path))
    assert len(inv.items) == len(detail["items"])
    for item, exp in zip(inv.items, detail["items"]):
        for field_name, value in exp.items():
            actual = getattr(item, field_name)
            if field_name in ("quantity", "unit_price", "amount", "tax"):
                assert actual == Decimal(value), f"{field_name}: {actual} != {value}"
            else:
                assert actual == value, f"{field_name}: {actual!r} != {value!r}"
