"""提取规则单测：用合成视觉行覆盖关键分支（不依赖 OCR/PDF）。"""

from __future__ import annotations

from decimal import Decimal

from app.engines.base import EngineResult, VLine
from app.extractor import extract, parse_money

# 列锚点与真实数电票一致（见 AGENTS.md 版式说明）
_COL_X = {
    "name": (45.0, 113.0),
    "spec": (119.0, 155.0),
    "unit": (190.0, 217.0),
    "quantity": (264.0, 291.0),
    "unit_price": (335.0, 362.0),
    "amount": (407.0, 434.0),
    "tax_rate": (446.0, 496.0),
    "tax": (551.0, 578.0),
}
_HEADER = [
    ("项目名称", 45.0, 81.0),
    ("规格型号", 119.0, 155.0),
    ("单", 190.0, 199.0),
    ("位", 208.0, 217.0),
    ("数", 264.0, 273.0),
    ("量", 282.0, 291.0),
    ("单", 335.0, 344.0),
    ("价", 353.0, 362.0),
    ("金", 407.0, 416.0),
    ("额", 425.0, 434.0),
    ("税率/征收率", 446.0, 496.0),
    ("税", 551.0, 560.0),
    ("额", 569.0, 578.0),
]


def _frag(sem: str, text: str):
    x0, x1 = _COL_X[sem]
    return (text, x0, x1)


def make_vlines(
    *,
    two_col_party: bool = True,
    items_rows: list[list] | None = None,
    totals=("¥5200.00", "¥668.00"),
    tw="¥5868.00",
    cn="伍仟捌佰陆拾捌圆整",
    number="24317000000123456789",
    inv_date="2024年03月15日",
) -> list[VLine]:
    lines: list[VLine] = []
    y = [10.0]

    def add(frags):
        lines.append((y[0], frags))
        y[0] += 10.0

    add([("电子发票（增值税专用发票）", 200.0, 400.0)])
    add([("发票号码：", 380.0, 430.0), (number, 440.0, 560.0)])
    add([("开票日期：", 380.0, 430.0), (inv_date, 440.0, 560.0)])
    if two_col_party:
        add(
            [
                ("购", 30.0, 40.0),
                ("名称：", 45.0, 80.0),
                ("杭州示例科技有限公司", 85.0, 230.0),
                ("销", 300.0, 310.0),
                ("名称：", 315.0, 350.0),
                ("北京样例信息服务有限公司", 355.0, 530.0),
            ]
        )
    else:
        add([("购买方信息", 45.0, 120.0)])
        add([("名称：", 45.0, 80.0), ("杭州示例科技有限公司", 85.0, 230.0)])
        add([("销售方信息", 45.0, 120.0)])
        add([("名称：", 45.0, 80.0), ("北京样例信息服务有限公司", 85.0, 230.0)])
    add(_HEADER)
    for row in (
        items_rows
        if items_rows is not None
        else [
            [
                _frag("name", "*信息技术服务*软件开发服务"),
                _frag("unit", "项"),
                _frag("quantity", "1"),
                _frag("unit_price", "5000.00"),
                _frag("amount", "5000.00"),
                _frag("tax_rate", "13%"),
                _frag("tax", "650.00"),
            ],
            [
                _frag("name", "*运输服务*货物运输费"),
                _frag("unit", "次"),
                _frag("quantity", "2"),
                _frag("unit_price", "100.00"),
                _frag("amount", "200.00"),
                _frag("tax_rate", "9%"),
                _frag("tax", "18.00"),
            ],
        ]
    ):
        add(row)
    add(
        [
            ("合", 58.0, 67.0),
            ("计", 103.0, 112.0),
            (totals[0], 402.0, 434.0),
            (totals[1], 551.0, 578.0),
        ]
    )
    add(
        [
            ("价税合计（大写）", 45.0, 140.0),
            (cn, 150.0, 300.0),
            ("（小写）", 310.0, 360.0),
            (tw, 370.0, 430.0),
        ]
    )
    add([("开票人：", 45.0, 95.0), ("张三", 100.0, 130.0)])
    return lines


def do_extract(vlines):
    return extract(EngineResult(text="", vlines=vlines, engine="test"))


class TestScalars:
    def test_full_two_items_multi_rate(self):
        inv = do_extract(make_vlines())
        assert inv.invoice_type == "电子发票（增值税专用发票）"
        assert inv.invoice_number == "24317000000123456789"
        assert str(inv.invoice_date) == "2024-03-15"
        assert inv.buyer_name == "杭州示例科技有限公司"
        assert inv.seller_name == "北京样例信息服务有限公司"
        assert inv.total_amount == Decimal("5200.00")
        assert inv.total_tax == Decimal("668.00")
        assert inv.total_with_tax == Decimal("5868.00")
        assert inv.total_with_tax_cn == "伍仟捌佰陆拾捌圆整"
        assert len(inv.items) == 2
        assert inv.items[0].name == "*信息技术服务*软件开发服务"
        assert inv.items[0].amount == Decimal("5000.00")
        assert inv.items[1].tax_rate == "9%"
        assert inv.multi_rate is True
        assert inv.tax_rate == ""
        assert inv.issues == []

    def test_single_rate(self):
        rows = [
            [
                _frag("name", "*餐饮服务*餐饮费"),
                _frag("amount", "504.95"),
                _frag("tax_rate", "1%"),
                _frag("tax", "5.05"),
            ]
        ]
        inv = do_extract(
            make_vlines(
                items_rows=rows,
                totals=("¥504.95", "¥5.05"),
                tw="¥510.00",
                cn="伍佰壹拾圆整",
            )
        )
        assert inv.tax_rate == "1%"
        assert inv.multi_rate is False
        assert inv.issues == []

    def test_sequential_party(self):
        inv = do_extract(make_vlines(two_col_party=False))
        assert inv.buyer_name == "杭州示例科技有限公司"
        assert inv.seller_name == "北京样例信息服务有限公司"

    def test_red_letter_negative(self):
        rows = [
            [
                _frag("name", "*餐饮服务*餐饮费"),
                _frag("amount", "-100.00"),
                _frag("tax_rate", "6%"),
                _frag("tax", "-6.00"),
            ]
        ]
        inv = do_extract(
            make_vlines(
                items_rows=rows,
                totals=("-¥100.00", "-¥6.00"),
                tw="-¥106.00",
                cn="负壹佰零陆圆整",
            )
        )
        assert inv.total_amount == Decimal("-100.00")
        assert inv.items[0].amount == Decimal("-100.00")
        assert inv.issues == []

    def test_continuation_rows_merge(self):
        rows = [
            [
                _frag("name", "*酒*某白酒"),
                _frag("spec", "500ml"),
                _frag("unit", "瓶"),
                _frag("quantity", "2"),
                _frag("unit_price", "316.815"),
                _frag("amount", "633.63"),
                _frag("tax_rate", "13%"),
                _frag("tax", "82.37"),
            ],
            [_frag("name", "（礼袋赠品）")],  # 名称跨行续行
        ]
        inv = do_extract(
            make_vlines(
                items_rows=rows,
                totals=("¥633.63", "¥82.37"),
                tw="¥716.00",
                cn="柒佰壹拾陆圆整",
            )
        )
        assert len(inv.items) == 1
        assert inv.items[0].name == "*酒*某白酒（礼袋赠品）"
        assert inv.items[0].spec == "500ml"

    def test_money_only_row_skipped(self):
        # 合计文字未与金额聚类到同一行时，纯金额行不应生成空明细
        rows = [
            [
                _frag("name", "*餐饮服务*餐饮费"),
                _frag("amount", "504.95"),
                _frag("tax_rate", "1%"),
                _frag("tax", "5.05"),
            ],
        ]
        vlines = make_vlines(
            items_rows=rows,
            totals=("¥504.95", "¥5.05"),
            tw="¥510.00",
            cn="伍佰壹拾圆整",
        )
        # 把合计行拆成两行：金额一行、文字一行
        idx = len(vlines) - 2
        money_frags = [f for f in vlines[idx][1] if "¥" in f[0]]
        text_frags = [f for f in vlines[idx][1] if "¥" not in f[0]]
        vlines[idx] = (vlines[idx][0], money_frags)
        vlines.insert(idx + 1, (vlines[idx][0] + 1.0, text_frags))
        inv = do_extract(vlines)
        assert len(inv.items) == 1
        assert inv.total_amount == Decimal("504.95")


class TestValidation:
    def test_sum_mismatch_flagged(self):
        rows = [
            [
                _frag("name", "*餐饮服务*餐饮费"),
                _frag("amount", "500.00"),
                _frag("tax_rate", "1%"),
                _frag("tax", "5.00"),
            ]
        ]
        inv = do_extract(
            make_vlines(
                items_rows=rows,
                totals=("¥504.95", "¥5.05"),
                tw="¥510.00",
                cn="伍佰壹拾圆整",
            )
        )
        assert any("金额合计" in i and "不符" in i for i in inv.issues)
        assert any("税额合计" in i and "不符" in i for i in inv.issues)

    def test_total_with_tax_derived(self):
        rows = [
            [
                _frag("name", "*餐饮服务*餐饮费"),
                _frag("amount", "504.95"),
                _frag("tax_rate", "1%"),
                _frag("tax", "5.05"),
            ]
        ]
        vlines = make_vlines(
            items_rows=rows,
            totals=("¥504.95", "¥5.05"),
            tw="¥510.00",
            cn="伍佰壹拾圆整",
        )
        # 移除（小写）金额，价税合计应推算
        last = vlines[-2][1]
        vlines[-2] = (vlines[-2][0], [f for f in last if "¥" not in f[0]])
        inv = do_extract(vlines)
        assert inv.total_with_tax == Decimal("510.00")
        assert any("推算" in i for i in inv.issues)

    def test_missing_number_flagged(self):
        vlines = make_vlines()
        vlines[1] = (vlines[1][0], [("发票号码：", 380.0, 430.0)])
        inv = do_extract(vlines)
        assert inv.invoice_number == ""
        assert any("发票号码" in i for i in inv.issues)


class TestMoneyParse:
    def test_variants(self):
        assert parse_money("¥1,234.56") == Decimal("1234.56")
        assert parse_money("-¥100.00") == Decimal("-100.00")
        assert parse_money("¥-100.00") == Decimal("-100.00")
        assert parse_money(" 590.00 ") == Decimal("590.00")
        assert parse_money("") is None
        assert parse_money("免税") is None
