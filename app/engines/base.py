"""识别引擎抽象：各引擎统一输出 EngineResult（视觉行结构）。

版式说明（基于真实数电票样票实测）：
PDF 文本流中「标签」和「值」分离（先输出全部标签、后输出值），
必须按文字坐标把碎片聚类成视觉行（VLine），标签与值才会落到同一行。
明细表格无内框线，find_tables 会把整张票压成一格，不可用；
明细列按表头碎片的 x 坐标确定列锚点，再按碎片中心 x 归属列。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

# 一个文字碎片：(文本, x0, x1)
Frag = tuple[str, float, float]
# 一条视觉行：(行中心y, 按x排序的碎片列表)
VLine = tuple[float, list[Frag]]


@dataclass
class EngineResult:
    text: str = ""  # 全文文本（调试用）
    vlines: list[VLine] = field(default_factory=list)
    engine: str = ""


class Engine(Protocol):
    name: str

    async def recognize(self, file_path: Path) -> EngineResult: ...


def detect_file_type(path: Path) -> str:
    """按魔数判断文件类型：pdf / image / xml / ofd / unknown。"""
    with open(path, "rb") as f:
        head = f.read(512).lstrip()
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        return "image"
    if head[:5].lower() == b"<?xml" or head.startswith(b"<"):
        return "xml"
    if head[:2] == b"PK":  # OFD 是 zip 容器
        return "ofd"
    return "unknown"


def cluster_words(
    words: list[tuple[float, float, float, float, str]], y_tol: float = 3.0
) -> list[VLine]:
    """把 (x0, y0, x1, y1, text) 碎片按 y 中心聚类成视觉行，行内按 x 排序。

    y_tol=3pt 在数电票样票上实测可正确合并同一行的碎片（含上下偏差 1pt 的合计行），
    且不会把 12pt 行距的明细续行并到一起。
    """
    pts = sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[dict] = []
    for x0, y0, x1, y1, text in pts:
        yc = (y0 + y1) / 2
        for ln in lines:
            if abs(ln["yc"] - yc) <= y_tol:
                ln["frags"].append((text, x0, x1))
                ln["yc"] = (ln["yc"] * ln["n"] + yc) / (ln["n"] + 1)
                ln["n"] += 1
                break
        else:
            lines.append({"yc": yc, "n": 1, "frags": [(text, x0, x1)]})
    out: list[VLine] = [
        (ln["yc"], sorted(ln["frags"], key=lambda f: f[1])) for ln in lines
    ]
    out.sort(key=lambda line: line[0])
    return out
