"""端到端集成测试：真实 PDF → 下载(mock) → 识别 → 回写(mock) 全链路。

期望值不硬编码（真实发票信息不入库），而是以提取器结果为基准验证链路一致性；
绝对正确性由 test_samples_regression.py 保证。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
import respx

from app.engines.pdf_text import PdfTextEngine
from app.extractor import extract
from app.jdy_client import JdyClient
from app.models import STATUS_OK, STATUS_WARN
from app.store import TaskStore
from app.worker import Worker

SAMPLES = Path(__file__).parent / "samples"
_PDFS = sorted(SAMPLES.glob("*.pdf")) if SAMPLES.exists() else []
pytestmark = pytest.mark.skipif(not _PDFS, reason="无样票")


async def test_e2e_pdf_to_writeback(settings, fmap, tmp_path):
    sample = _PDFS[0]
    expected = extract(await PdfTextEngine().recognize(sample))
    expected_status = STATUS_OK if not expected.issues else STATUS_WARN

    with respx.mock(assert_all_called=False) as router:
        router.get("https://files.example.com/inv1.pdf").mock(
            return_value=httpx.Response(200, content=sample.read_bytes())
        )
        update_route = router.post(
            "https://api.jiandaoyun.com/api/v5/app/entry/data/update"
        ).mock(return_value=httpx.Response(200, json={"data": {"_id": "d1"}}))

        store = TaskStore(tmp_path / "tasks.db")
        jdy = JdyClient(settings)
        worker = Worker(settings, fmap, store, jdy)
        await worker.start()
        try:
            assert (
                await worker.submit(
                    "d1", "发票.pdf", "https://files.example.com/inv1.pdf"
                )
                is True
            )
            assert (
                await worker.submit(
                    "d1", "发票.pdf", "https://files.example.com/inv1.pdf"
                )
                is False
            )  # 幂等
            await asyncio.wait_for(worker._queue.join(), timeout=15)
        finally:
            await worker.stop()
            await jdy.close()

    task = store.get("d1")
    assert task["status"] == "done"
    assert task["engine"] == "pdf_text"

    # 回写 2 次：识别中 + 最终结果
    assert update_route.call_count == 2
    final = json.loads(update_route.calls[-1].request.content)["data"]
    assert final["_widget_status"] == {"value": expected_status}
    assert final["_widget_number"] == {"value": expected.invoice_number}
    assert final["_widget_type"] == {"value": expected.invoice_type}
    assert final["_widget_buyer"] == {"value": expected.buyer_name}
    assert final["_widget_seller"] == {"value": expected.seller_name}
    assert final["_widget_amount"] == {"value": float(expected.total_amount)}
    assert final["_widget_tax"] == {"value": float(expected.total_tax)}
    assert final["_widget_total"] == {"value": float(expected.total_with_tax)}
    rows = final["_widget_sub"]["value"]
    assert len(rows) == len(expected.items)
    assert rows[0]["_widget_s_name"] == {"value": expected.items[0].name}
    assert rows[0]["_widget_s_amount"] == {"value": float(expected.items[0].amount)}


async def test_e2e_retryable_then_success(settings, fmap, tmp_path):
    """下载失败一次后重试成功。"""
    pdf_bytes = _PDFS[0].read_bytes()
    with respx.mock(assert_all_called=False) as router:
        dl = router.get("https://files.example.com/inv2.pdf")
        dl.side_effect = [
            httpx.Response(503),
            httpx.Response(200, content=pdf_bytes),
        ]
        router.post("https://api.jiandaoyun.com/api/v5/app/entry/data/update").mock(
            return_value=httpx.Response(200, json={"data": {"_id": "d2"}})
        )
        store = TaskStore(tmp_path / "tasks.db")
        jdy = JdyClient(settings)
        worker = Worker(settings, fmap, store, jdy)
        import app.worker as worker_mod

        worker_mod.RETRY_DELAYS = [0.01, 0.01, 0.01]  # 测试加速
        await worker.start()
        try:
            await worker.submit("d2", "发票.pdf", "https://files.example.com/inv2.pdf")
            await asyncio.wait_for(worker._queue.join(), timeout=15)
        finally:
            await worker.stop()
            await jdy.close()
    assert store.get("d2")["status"] == "done"
    assert dl.call_count == 2
