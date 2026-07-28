"""发票字段提取：锚点规则 + 坐标切列 + 勾稽校验（对三种引擎输出统一处理）。

输入统一为视觉行（VLine）结构：
- 标量字段（号码/日期/双方/合计/价税合计）：行内碎片按 x 拼接 → NFKC+去空白 → 正则锚点
- 明细行：表头碎片按已知列名顺序组装出列锚点 x 区间 → 相邻列中点为界 →
  数据行碎片按中心 x 归属列；只有名称列内容的行视为跨行续行并入上一行
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import pairwise

from .engines.base import EngineResult, VLine
from .models import InvoiceData, InvoiceItem

TOL = Decimal("0.01")
_Q2 = Decimal("0.01")

# 金额片段：允许 -¥100.00 / ¥-100.00 / 1,234.56
_MONEY = r"(-?[¥￥]?-?\d[\d,]*\.\d{2})"

_TYPE_PATTERNS = [
    r"电子发票[（(][^）)\s]+[)）]",
    r"增值税电子普通发票",
    r"增值税专用发票",
    r"增值税普通发票",
    r"机动车销售统一发票",
    r"二手车销售统一发票",
]

_NAME_RE = re.compile(
    r"名称[:：](.+?)(?=[购买方信息销售]{0,2}名称[:：]|[购买方信息销售]{0,2}统一社会信用代码|$)"
)

# 明细列（票面从左到右）；别名用于表头碎片组装
_COLUMNS: list[tuple[str, str]] = [
    ("name", "项目名称"),
    ("spec", "规格型号"),
    ("unit", "单位"),
    ("quantity", "数量"),
    ("unit_price", "单价"),
    ("amount", "金额"),
    ("tax_rate", "税率"),
    ("tax", "税额"),
]


def _norm(s: str) -> str:
    """NFKC + 去空白：兼容全角字符、等宽空格、Kangxi 部首（如 ⼦→子）。仅用于锚点匹配。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def _clean(s: str) -> str:
    """去空白但保留原字符（全角括号等）：用于要存库的文本值。"""
    return re.sub(r"\s+", "", s or "")


def parse_money(s: str) -> Decimal | None:
    t = _norm(s).replace("¥", "").replace(",", "")
    if not t:
        return None
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


# 数量/单价与金额同样的清洗逻辑（票面上无 ¥ 也能通过）
parse_number = parse_money


def _line_text(frags: list[tuple[str, float, float]]) -> str:
    return _norm("".join(f[0] for f in sorted(frags, key=lambda f: f[1])))


def extract(result: EngineResult) -> InvoiceData:
    lines = [t for t in (_line_text(frags) for _, frags in result.vlines) if t]
    inv = InvoiceData(engine=result.engine)
    inv.invoice_type = _extract_type(lines)
    if not inv.invoice_type:
        inv.issues.append("未识别到发票类别")
    inv.invoice_number = _extract_number(lines, inv.issues)
    inv.invoice_code = _extract_code(lines)
    inv.invoice_date = _extract_date(lines, inv.issues)
    inv.buyer_name, inv.seller_name = _extract_parties(result.vlines)
    if not inv.buyer_name:
        inv.issues.append("未识别到购买方名称")
    if not inv.seller_name:
        inv.issues.append("未识别到销售方名称")
    inv.total_amount, inv.total_tax = _extract_totals(lines, inv.issues)
    inv.total_with_tax = _extract_total_with_tax(lines)
    inv.total_with_tax_cn = _extract_total_cn(lines)
    inv.items = _extract_items(result.vlines, inv.issues)
    rates = {it.tax_rate for it in inv.items if it.tax_rate}
    if len(rates) == 1:
        inv.tax_rate = next(iter(rates))
    elif len(rates) > 1:
        inv.multi_rate = True
    _validate(inv)
    return inv


def _extract_type(lines: list[str]) -> str:
    for ln in lines:
        for pat in _TYPE_PATTERNS:
            m = re.search(pat, ln)
            if m:
                # 票面标题为全角括号，恢复展示形态
                return m.group(0).replace("(", "（").replace(")", "）")
    return ""


def _extract_number(lines: list[str], issues: list[str]) -> str:
    for ln in lines:
        m = re.search(r"发票号码[:：]?(\d{20}|\d{8})(?!\d)", ln)
        if m:
            return m.group(1)
    issues.append("未识别到发票号码")
    return ""


def _extract_code(lines: list[str]) -> str:
    for ln in lines:
        m = re.search(r"发票代码[:：]?(\d{10,12})(?!\d)", ln)
        if m:
            return m.group(1)
    return ""


def _extract_date(lines: list[str], issues: list[str]) -> date | None:
    for ln in lines:
        m = re.search(
            r"开票日期[:：]?(\d{4})年(\d{1,2})月(\d{1,2})日", ln
        ) or re.search(r"开票日期[:：]?(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", ln)
        if not m:
            continue
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if d > date.today():  # noqa: DTZ011 只需本地日历日比较，容器内 TZ=Asia/Shanghai
            issues.append(f"开票日期晚于当前日期: {d.isoformat()}")
        return d
    issues.append("未识别到开票日期")
    return None


def _extract_parties(vlines: list[VLine]) -> tuple[str, str]:
    """购买方/销售方：同一视觉行两个「名称：」→ 左买右卖；否则按出现顺序。

    优先按碎片边界取值（「名称：」标签碎片的下一个碎片，竖排「购/销」噪声字
    是独立碎片不会粘进来）；碎片粘连（OCR 整行一个框）时退回正则提取。
    """
    buyer = seller = ""
    singles: list[str] = []
    for _, frags in vlines:
        names: list[str] = []
        expect_value = False
        for text, _, _ in sorted(frags, key=lambda f: f[1]):
            t = _norm(text)
            if not t:
                continue
            if expect_value:
                names.append(_clean(text))
                expect_value = False
                continue
            if t in ("名称:", "名称："):
                expect_value = True
            elif "名称" in t:
                names.extend(_clean(n) for n in _NAME_RE.findall(t))
        if len(names) >= 2:
            buyer = buyer or names[0]
            seller = seller or names[1]
        elif len(names) == 1:
            singles.append(names[0])
    if not buyer and singles:
        buyer = singles[0]
    if not seller and len(singles) > 1:
        seller = singles[1]
    return buyer, seller


def _extract_totals(
    lines: list[str], issues: list[str]
) -> tuple[Decimal | None, Decimal | None]:
    for ln in lines:
        m = re.search(r"(?<!价税)合计" + _MONEY + _MONEY, ln)
        if m:
            return parse_money(m.group(1)), parse_money(m.group(2))
    issues.append("未识别到合计金额/税额")
    return None, None


def _extract_total_with_tax(lines: list[str]) -> Decimal | None:
    for ln in lines:
        m = re.search(r"[（(]小写[)）]" + _MONEY, ln)
        if m:
            return parse_money(m.group(1))
    return None


def _extract_total_cn(lines: list[str]) -> str:
    for ln in lines:
        m = re.search(r"价税合计[（(]大写[)）](.*?)[（(]小写[)）]", ln)
        if m:
            return m.group(1)
    return ""


def _find_header(
    vlines: list[VLine],
) -> tuple[int, list[tuple[str, float, float]]] | None:
    """定位明细表头行，按已知列名顺序组装列锚点 [(语义, x0, x1)]。

    表头单元格常被拆成单字碎片（「单 位」「税 额」），用「别名前缀累计」组装；
    「税率/征收率」整体以「税率」开头，单片即整列。缓冲可容忍表头内的噪声碎片。
    """
    for i, (_, frags) in enumerate(vlines):
        joined = "".join(_norm(f[0]) for f in frags)
        if "项目名称" not in joined:
            continue
        cols: list[tuple[str, float, float]] = []
        buf, bx0 = "", 0.0
        ei = 0
        for text, x0, x1 in sorted(frags, key=lambda f: f[1]):
            if ei >= len(_COLUMNS):
                break
            sem, alias = _COLUMNS[ei]
            t = _norm(text).replace("/", "")
            if not t:
                continue
            cand = buf + t
            if alias.startswith(cand):  # 前缀累计中（单→单位、税→税额）
                if not buf:
                    bx0 = x0
                buf = cand
                if buf == alias:
                    cols.append((sem, bx0, x1))
                    buf = ""
                    ei += 1
            elif t.startswith(alias):  # 单片整列（税率征收率、项目名称）
                cols.append((sem, x0, x1))
                buf = ""
                ei += 1
        if len(cols) >= 4 and cols[0][0] == "name":
            return i, cols
    return None


def _extract_items(vlines: list[VLine], issues: list[str]) -> list[InvoiceItem]:
    found = _find_header(vlines)
    if not found:
        issues.append("未找到明细表头（项目名称）")
        return []
    hi, cols = found
    # 相邻列锚点中点为分界
    bounds = [(c[2] + n[1]) / 2 for c, n in pairwise(cols)]
    items: list[InvoiceItem] = []
    for _, frags in vlines[hi + 1 :]:
        line_text = "".join(_norm(f[0]) for f in frags)
        if (
            "合计" in line_text
            or "价税合计" in line_text
            or "备注" in line_text
            or "开票人" in line_text
        ):
            break
        cells: dict[str, list[str]] = {}
        for text, x0, x1 in frags:
            if not text.strip():
                continue
            xc = (x0 + x1) / 2
            ci = 0
            while ci < len(bounds) and xc > bounds[ci]:
                ci += 1
            if ci < len(cols):
                cells.setdefault(cols[ci][0], []).append(text.strip())

        def cell(sem: str, _cells: dict = cells) -> str:
            return "".join(_cells.get(sem, []))

        name = _clean(cell("name"))
        amount = parse_money(cell("amount"))
        tax = parse_money(cell("tax"))
        rate = _norm(cell("tax_rate"))
        if not name and amount is None and tax is None:
            continue
        # 纯金额行（合计行文本未被聚类到同行时的兜底）：跳过
        if not name and not cell("spec") and not cell("quantity"):
            continue
        if name and amount is None and tax is None and not rate and items:
            # 跨行续行：并入上一条明细的名称/规格
            prev = items[-1]
            prev.name += name
            if cell("spec"):
                prev.spec += _clean(cell("spec"))
            continue
        items.append(
            InvoiceItem(
                name=name,
                spec=_clean(cell("spec")),
                unit=_clean(cell("unit")),
                quantity=parse_number(cell("quantity")),
                unit_price=parse_number(cell("unit_price")),
                amount=amount,
                tax_rate=rate,
                tax=tax,
            )
        )
    if not items:
        issues.append("明细行为空")
    return items


def _validate(inv: InvoiceData) -> None:
    def q(d: Decimal) -> Decimal:
        return d.quantize(_Q2)

    if inv.items:
        sum_amount = sum((it.amount or Decimal(0) for it in inv.items), Decimal(0))
        sum_tax = sum((it.tax or Decimal(0) for it in inv.items), Decimal(0))
        if inv.total_amount is not None and abs(sum_amount - inv.total_amount) > TOL:
            inv.issues.append(
                f"金额合计({q(inv.total_amount)})与明细之和({q(sum_amount)})不符"
            )
        if inv.total_tax is not None and abs(sum_tax - inv.total_tax) > TOL:
            inv.issues.append(
                f"税额合计({q(inv.total_tax)})与明细之和({q(sum_tax)})不符"
            )
    if inv.total_amount is not None and inv.total_tax is not None:
        if inv.total_with_tax is not None:
            if abs(inv.total_amount + inv.total_tax - inv.total_with_tax) > TOL:
                inv.issues.append(
                    f"金额+税额({q(inv.total_amount + inv.total_tax)})与价税合计({q(inv.total_with_tax)})不符"
                )
        else:
            inv.total_with_tax = inv.total_amount + inv.total_tax
            inv.issues.append("价税合计缺失，按金额+税额推算")
    if inv.total_with_tax is None:
        inv.issues.append("未识别到价税合计")
