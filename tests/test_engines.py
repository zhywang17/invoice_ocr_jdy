"""文件类型探测 + XML 引擎测试。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.engines import XmlInvoiceEngine, detect_file_type
from app.extractor import extract
from app.models import RecognitionError

XML_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<Invoice>
  <Header>
    <InvoiceType>电子发票（普通发票）</InvoiceType>
    <InvoiceNum>24317000000123456789</InvoiceNum>
    <IssueDate>2024-03-15</IssueDate>
  </Header>
  <Parties>
    <BuyerName>杭州示例科技有限公司</BuyerName>
    <SellerName>北京样例信息服务有限公司</SellerName>
  </Parties>
  <Details>
    <Item>
      <Name>*信息技术服务*软件开发服务</Name>
      <Unit>项</Unit>
      <Quantity>1</Quantity>
      <UnitPrice>5000.00</UnitPrice>
      <Amount>5000.00</Amount>
      <TaxRate>13%</TaxRate>
      <Tax>650.00</Tax>
    </Item>
    <Item>
      <Name>*运输服务*货物运输费</Name>
      <Unit>次</Unit>
      <Quantity>2</Quantity>
      <UnitPrice>100.00</UnitPrice>
      <Amount>200.00</Amount>
      <TaxRate>9%</TaxRate>
      <Tax>18.00</Tax>
    </Item>
  </Details>
  <Summary>
    <TotalTaxFreeAmount>5200.00</TotalTaxFreeAmount>
    <TotalTax>668.00</TotalTax>
    <TotalWithTax>5868.00</TotalWithTax>
  </Summary>
</Invoice>
"""


class TestDetectFileType:
    def test_magic(self, tmp_path):
        cases = {
            b"%PDF-1.7 xxx": "pdf",
            b"\xff\xd8\xff\xe0JFIF": "image",
            b"\x89PNG\r\n\x1a\nxxxx": "image",
            b'<?xml version="1.0"?>': "xml",
            b"  <Invoice>": "xml",
            b"PK\x03\x04xxxx": "ofd",
            b"\x00\x01\x02\x03": "unknown",
        }
        for content, expected in cases.items():
            p = tmp_path / "f.bin"
            p.write_bytes(content)
            assert detect_file_type(p) == expected, content


class TestXmlEngine:
    async def test_parse_and_extract(self, tmp_path):
        p = tmp_path / "invoice.xml"
        p.write_text(XML_SAMPLE, encoding="utf-8")
        result = await XmlInvoiceEngine().recognize(p)
        inv = extract(result)
        assert inv.invoice_number == "24317000000123456789"
        assert inv.invoice_type == "电子发票（普通发票）"
        assert str(inv.invoice_date) == "2024-03-15"
        assert inv.buyer_name == "杭州示例科技有限公司"
        assert inv.seller_name == "北京样例信息服务有限公司"
        assert inv.total_amount == Decimal("5200.00")
        assert inv.total_tax == Decimal("668.00")
        assert inv.total_with_tax == Decimal("5868.00")
        assert len(inv.items) == 2
        assert inv.items[0].name == "*信息技术服务*软件开发服务"
        assert inv.items[1].tax_rate == "9%"
        assert inv.multi_rate is True
        assert inv.issues == []

    async def test_unknown_xml_rejected(self, tmp_path):
        p = tmp_path / "bad.xml"
        p.write_text(
            "<?xml version='1.0'?><Root><Foo>bar</Foo></Root>", encoding="utf-8"
        )
        with pytest.raises(RecognitionError):
            await XmlInvoiceEngine().recognize(p)
