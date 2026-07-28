"""本地调试：打印 PDF 的视觉行与提取结果（调规则用）。

用法：.venv/bin/python scripts/dump_pdf_text.py <发票.pdf>
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.engines.pdf_text import PdfTextEngine
from app.extractor import extract


async def main(path: str) -> None:
    result = await PdfTextEngine().recognize(Path(path))
    print("===== 视觉行 =====")
    for yc, frags in result.vlines:
        print(
            f"{yc:7.1f}  "
            + " | ".join(f"{t}[{x0:.0f}-{x1:.0f}]" for t, x0, x1 in frags)
        )
    inv = extract(result)
    print("\n===== 提取结果 =====")
    print(inv.model_dump_json(indent=2))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
