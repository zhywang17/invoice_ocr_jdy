"""简道云客户端契约测试：报文结构 + 错误分类。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import httpx
import pytest
import respx

from app.config import Settings
from app.jdy_client import JdyClient, JdyError, build_data_body
from app.models import InvoiceData, InvoiceItem, RetryableError


def make_invoice() -> InvoiceData:
    return InvoiceData(
        invoice_type="电子发票（普通发票）",
        invoice_number="24317000000123456789",
        invoice_date=date(2024, 3, 15),
        buyer_name="杭州示例科技有限公司",
        seller_name="北京样例信息服务有限公司",
        total_amount=Decimal("5000.00"),
        total_tax=Decimal("650.00"),
        total_with_tax=Decimal("5650.00"),
        total_with_tax_cn="伍仟陆佰伍拾圆整",
        tax_rate="13%",
        items=[
            InvoiceItem(
                name="*信息技术服务*软件开发服务",
                unit="项",
                quantity=Decimal(1),
                unit_price=Decimal("5000.00"),
                amount=Decimal("5000.00"),
                tax_rate="13%",
                tax=Decimal("650.00"),
            )
        ],
    )


class TestBuildDataBody:
    def test_structure(self, fmap):
        body = build_data_body(make_invoice(), fmap, "识别成功", "")
        assert body["_widget_status"] == {"value": "识别成功"}
        assert body["_widget_remark"] == {"value": ""}
        assert body["_widget_number"] == {"value": "24317000000123456789"}
        assert body["_widget_date"] == {"value": "2024-03-15T00:00:00.000Z"}
        assert body["_widget_amount"] == {"value": 5000.0}
        assert body["_widget_rate"] == {"value": "13%"}
        rows = body["_widget_sub"]["value"]
        assert len(rows) == 1
        assert rows[0]["_widget_s_name"] == {"value": "*信息技术服务*软件开发服务"}
        assert rows[0]["_widget_s_qty"] == {"value": 1.0}
        assert rows[0]["_widget_s_rate"] == {"value": "13%"}

    def test_empty_fields_omitted(self, fmap):
        inv = InvoiceData(invoice_number="12345678")  # 其余字段空
        body = build_data_body(inv, fmap, "识别异常", "未识别到购买方名称")
        assert "_widget_date" not in body
        assert "_widget_amount" not in body
        assert "_widget_sub" not in body  # 无明细不写子表单
        assert body["_widget_remark"] == {"value": "未识别到购买方名称"}

    def test_multi_rate_tax_rate_omitted(self, fmap):
        inv = make_invoice()
        inv.tax_rate = ""
        inv.multi_rate = True
        body = build_data_body(inv, fmap, "识别成功", "多税率发票，建议线下报销")
        assert "_widget_rate" not in body

    def test_none_invoice_only_status(self, fmap):
        body = build_data_body(None, fmap, "识别失败", "PDF 打开失败")
        assert body == {
            "_widget_status": {"value": "识别失败"},
            "_widget_remark": {"value": "PDF 打开失败"},
        }


@pytest.fixture()
def jdy_settings(settings: Settings) -> Settings:
    return settings


class TestJdyClient:
    async def test_update_success(self, jdy_settings, fmap):
        with respx.mock(base_url="https://api.jiandaoyun.com") as mock:
            route = mock.post("/api/v5/app/entry/data/update").mock(
                return_value=httpx.Response(200, json={"data": {"_id": "abc"}})
            )
            client = JdyClient(jdy_settings)
            try:
                body = build_data_body(make_invoice(), fmap, "识别成功", "")
                resp = await client.update_record("abc", body)
            finally:
                await client.close()
        assert resp["data"]["_id"] == "abc"
        sent = route.calls[0].request
        assert sent.headers["Authorization"] == "Bearer test-key"
        import json

        payload = json.loads(sent.content)
        assert payload["app_id"] == "test-app"
        assert payload["entry_id"] == "test-entry"
        assert payload["data_id"] == "abc"
        assert payload["data"]["_widget_number"] == {"value": "24317000000123456789"}

    async def test_business_error_not_retryable(self, jdy_settings):
        with respx.mock(base_url="https://api.jiandaoyun.com") as mock:
            mock.post("/api/v5/app/entry/data/update").mock(
                return_value=httpx.Response(
                    400, json={"code": 17018, "msg": "无效的 API Key"}
                )
            )
            client = JdyClient(jdy_settings)
            try:
                with pytest.raises(JdyError) as exc:
                    await client.update_record("abc", {})
            finally:
                await client.close()
        assert exc.value.code == 17018

    @pytest.mark.parametrize(
        "status,body",
        [
            (429, {"code": 429, "msg": "too many"}),
            (400, {"code": 8304, "msg": "单接口频率超限"}),
            (500, {"msg": "server error"}),
        ],
    )
    async def test_retryable_errors(self, jdy_settings, status, body):
        with respx.mock(base_url="https://api.jiandaoyun.com") as mock:
            mock.post("/api/v5/app/entry/data/update").mock(
                return_value=httpx.Response(status, json=body)
            )
            client = JdyClient(jdy_settings)
            try:
                with pytest.raises(RetryableError):
                    await client.update_record("abc", {})
            finally:
                await client.close()
