"""PaddleOCR 兜底引擎：图片/扫描 PDF → OCR 容器 → 视觉行。

OCR 容器返回带框文字（text/score/box），按框坐标聚类成视觉行后走统一提取管线。
PDF 先由 PyMuPDF 按 200 DPI 渲染成 PNG（CPU 上 A4 约 1s/页）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pymupdf

from ..models import RecognitionError, RetryableError
from .base import EngineResult, cluster_words

RENDER_DPI = 200


class PaddleOcrEngine:
    name = "paddle"

    def __init__(self, base_url: str, timeout: float = 60.0):
        self._url = base_url.rstrip("/") + "/ocr"
        self._timeout = timeout

    async def recognize(self, file_path: Path) -> EngineResult:
        images = await asyncio.to_thread(self._to_images, Path(file_path))
        vlines = []
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for img in images:
                lines = await self._ocr_one(client, img)
                words = []
                for line in lines:
                    xs = [p[0] for p in line["box"]]
                    ys = [p[1] for p in line["box"]]
                    words.append((min(xs), min(ys), max(xs), max(ys), line["text"]))
                # 逐页聚类再拼接
                vlines.extend(cluster_words(words))
        if not vlines:
            raise RecognitionError("OCR 未识别到任何文字")
        return EngineResult(
            text="\n".join("".join(f[0] for f in frags) for _, frags in vlines),
            vlines=vlines,
            engine=self.name,
        )

    async def _ocr_one(self, client: httpx.AsyncClient, img: bytes) -> list[dict]:
        try:
            resp = await client.post(
                self._url, files={"file": ("page.png", img, "image/png")}
            )
        except httpx.HTTPError as e:
            raise RetryableError(f"OCR 服务网络错误: {e}") from e
        if resp.status_code >= 500:
            raise RetryableError(f"OCR 服务错误: HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise RecognitionError(f"OCR 请求失败: HTTP {resp.status_code}")
        return resp.json().get("lines", [])

    @staticmethod
    def _to_images(path: Path) -> list[bytes]:
        """图片直接读取；PDF 渲染为 PNG 列表。"""
        head = path.read_bytes()[:8]
        if head.startswith(b"%PDF"):
            out = []
            with pymupdf.open(path) as doc:
                for page in doc:
                    out.append(page.get_pixmap(dpi=RENDER_DPI).tobytes("png"))
            return out
        return [path.read_bytes()]
