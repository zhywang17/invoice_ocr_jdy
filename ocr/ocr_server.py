"""PaddleOCR HTTP 服务：POST /ocr（multipart 图片）→ 带框文字行。

同时兼容 PaddleOCR 3.x（predict / rec_texts）与 2.x（ocr / 嵌套列表）的返回结构，
版本升级时无需改调用方（app 容器）。模型在首次请求前预热，避免首单超时。
"""

from __future__ import annotations

import asyncio
import io
import logging

import numpy as np
from fastapi import FastAPI, File, HTTPException, UploadFile
from paddleocr import PaddleOCR
from PIL import Image

log = logging.getLogger("ocr")
app = FastAPI(title="invoice-ocr")
_ocr: PaddleOCR | None = None


def get_ocr() -> PaddleOCR:
    global _ocr
    if _ocr is None:
        log.info("加载 PaddleOCR 模型（中文）...")
        try:  # 3.x 参数
            _ocr = PaddleOCR(
                lang="ch",
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=True,
            )
        except TypeError:  # 2.x 参数
            _ocr = PaddleOCR(lang="ch", use_angle_cls=True)
        log.info("模型加载完成")
    return _ocr


def _run(ocr: PaddleOCR, img: np.ndarray):
    if hasattr(ocr, "predict"):  # 3.x
        return ocr.predict(input=img)
    return ocr.ocr(img, cls=True)  # 2.x


def _adapt(result) -> list[dict]:
    """统一为 [{text, score, box:[[x,y],...]}]。"""
    lines: list[dict] = []
    if not result:
        return lines
    # 3.x：list[dict]，键 rec_texts / rec_scores / rec_polys
    if (
        isinstance(result, list)
        and isinstance(result[0], dict)
        and "rec_texts" in result[0]
    ):
        for page in result:
            texts = page.get("rec_texts", [])
            scores = page.get("rec_scores", [])
            polys = page.get("rec_polys", [])
            for t, s, p in zip(texts, scores, polys):
                pts = p.tolist() if hasattr(p, "tolist") else p
                lines.append(
                    {
                        "text": str(t),
                        "score": float(s),
                        "box": [[float(x), float(y)] for x, y in pts],
                    }
                )
        return lines
    # 2.x：[[[box,(text,score)],...]]（单图时外层可再包一层）
    flat = result
    if isinstance(result, list) and len(result) == 1 and isinstance(result[0], list):
        flat = result[0]
    for item in flat or []:
        try:
            box, (text, score) = item[0], item[1]
            lines.append(
                {
                    "text": str(text),
                    "score": float(score),
                    "box": [[float(x), float(y)] for x, y in box],
                }
            )
        except (TypeError, ValueError, IndexError):
            continue
    return lines


@app.on_event("startup")
def warmup() -> None:
    ocr = get_ocr()
    try:
        blank = (np.ones((64, 256, 3)) * 255).astype("uint8")
        _run(ocr, blank)
        log.info("OCR 预热完成")
    except Exception:
        log.exception("OCR 预热失败（首个真实请求将较慢）")


@app.post("/ocr")
async def ocr(file: UploadFile = File(...)):
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="empty file")
    try:
        img = np.array(Image.open(io.BytesIO(data)).convert("RGB"))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"无法解析图片: {e}") from e
    result = await asyncio.to_thread(_run, get_ocr(), img)
    return {"lines": _adapt(result)}


@app.get("/healthz")
def healthz():
    return {"status": "ok", "model_loaded": _ocr is not None}
