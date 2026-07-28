"""PDF 文本层引擎（主引擎）：提取文字坐标 → 视觉行，不走任何图像识别。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pymupdf

from ..models import NoTextLayerError, RecognitionError
from .base import EngineResult, cluster_words

# 全文可见字符低于该值判定为无文本层（扫描件）
MIN_TEXT_CHARS = 50


class PdfTextEngine:
    name = "pdf_text"

    async def recognize(self, file_path: Path) -> EngineResult:
        return await asyncio.to_thread(self._run, Path(file_path))

    def _run(self, path: Path) -> EngineResult:
        try:
            doc = pymupdf.open(path)
        except Exception as e:
            raise RecognitionError(f"PDF 打开失败: {e}") from e
        vlines = []
        text_parts: list[str] = []
        with doc:
            for page in doc:
                words = [(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")]
                text_parts.append("".join(w[4] for w in words))
                # 逐页聚类再拼接，避免跨页 y 坐标重叠导致串行
                vlines.extend(cluster_words(words))
        text = "".join(text_parts)
        if len(text.strip()) < MIN_TEXT_CHARS:
            raise NoTextLayerError("PDF 无文本层（疑似扫描件）")
        return EngineResult(text=text, vlines=vlines, engine=self.name)
