"""异步任务 Worker：下载附件 → 识别 → 提取校验 → 回写简道云。

核心约束（见 AGENTS.md）：
- Webhook 秒回 200，识别全部在这里异步做
- 重试仅针对 RetryableError（网络/限流/下游5xx），1s/4s/16s 指数退避，最多 3 次
- RecognitionError（文件问题）不重试，直接回写「识别失败」
- JdyError（Key/权限配置问题）不重试，任务置 failed 并打错误日志（回写大概率同样失败）
- 进程崩溃：SQLite 中未完成任务在启动时重新入队
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path

import httpx

from .config import FieldMap, Settings
from .engines import PaddleOcrEngine, PdfTextEngine, XmlInvoiceEngine, detect_file_type
from .extractor import extract
from .jdy_client import JdyClient, JdyError, build_data_body
from .models import (
    STATUS_FAIL,
    STATUS_OK,
    STATUS_PROCESSING,
    STATUS_UNSUPPORTED,
    STATUS_WARN,
    InvoiceData,
    NoTextLayerError,
    RecognitionError,
    RetryableError,
)
from .store import TaskStore

log = logging.getLogger("worker")

MAX_ATTEMPTS = 3
RETRY_DELAYS = [1.0, 4.0, 16.0]


def make_file_key(file_name: str, file_url: str) -> str:
    """幂等键：文件名 + URL 中的文件标识（区分同名不同文件）。"""
    token = file_url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    return f"{file_name}|{token}"


class Worker:
    def __init__(
        self, settings: Settings, fmap: FieldMap, store: TaskStore, jdy: JdyClient
    ):
        self._s = settings
        self._fmap = fmap
        self._store = store
        self._jdy = jdy
        self._queue: asyncio.Queue[dict] = asyncio.Queue()
        self._consumers: list[asyncio.Task] = []
        self._pdf = PdfTextEngine()
        self._xml = XmlInvoiceEngine()
        self._paddle = PaddleOcrEngine(settings.paddle_ocr_url, settings.ocr_timeout)
        self._tmp_dir = Path(settings.data_dir) / "tmp"
        self._tmp_dir.mkdir(parents=True, exist_ok=True)

    async def start(self) -> None:
        recovered = self._store.unfinished()
        for t in recovered:
            await self._queue.put(t)
        if recovered:
            log.warning("恢复未完成任务 %d 个", len(recovered))
        for i in range(self._s.worker_concurrency):
            self._consumers.append(
                asyncio.create_task(self._consume(), name=f"worker-{i}")
            )

    async def stop(self) -> None:
        for c in self._consumers:
            c.cancel()
        await asyncio.gather(*self._consumers, return_exceptions=True)

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    async def submit(
        self, data_id: str, file_name: str, file_url: str, file_count: int = 1
    ) -> bool:
        """幂等入队；重复推送返回 False。"""
        file_key = make_file_key(file_name, file_url)
        created = self._store.create(data_id, file_key, file_name, file_url, file_count)
        if created:
            await self._queue.put(
                {
                    "data_id": data_id,
                    "file_key": file_key,
                    "file_name": file_name,
                    "file_url": file_url,
                    "file_count": file_count,
                }
            )
        return created

    async def retry(self, data_id: str) -> bool:
        row = self._store.get(data_id)
        if not row:
            return False
        self._store.reset(data_id)
        await self._queue.put(row)
        return True

    async def _consume(self) -> None:
        while True:
            task = await self._queue.get()
            try:
                await self._process(task)
            except RetryableError as e:
                await self._handle_retryable(task, str(e))
            except JdyError as e:
                log.error("简道云配置错误，任务终止 data_id=%s: %s", task["data_id"], e)
                self._store.mark_failed(task["data_id"], task["file_key"], str(e))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("任务处理异常 data_id=%s", task.get("data_id"))
                await self._handle_retryable(task, "系统内部错误")
            finally:
                self._queue.task_done()

    async def _handle_retryable(self, task: dict, error: str) -> None:
        data_id, file_key = task["data_id"], task["file_key"]
        attempts = self._store.attempts(data_id, file_key)
        if attempts >= MAX_ATTEMPTS:
            log.error(
                "任务重试耗尽 data_id=%s attempts=%d error=%s", data_id, attempts, error
            )
            self._store.mark_failed(data_id, file_key, error)
            await self._safe_status(
                data_id, STATUS_FAIL, "识别服务暂时异常，请稍后重试或联系管理员"
            )
        else:
            self._store.note_retry(data_id, file_key, error)
            delay = RETRY_DELAYS[min(attempts - 1, len(RETRY_DELAYS) - 1)]
            log.warning(
                "任务将重试 data_id=%s attempts=%d delay=%ss error=%s",
                data_id,
                attempts,
                delay,
                error,
            )
            await asyncio.sleep(delay)
            await self._queue.put(task)

    async def _process(self, task: dict) -> None:
        data_id, file_key = task["data_id"], task["file_key"]
        self._store.mark_processing(data_id, file_key)
        log.info("开始识别 data_id=%s file=%s", data_id, task["file_name"])
        await self._safe_status(data_id, STATUS_PROCESSING, "")

        path = await self._download(task["file_url"], task["file_name"])
        try:
            ftype = detect_file_type(path)
            if ftype in ("ofd", "unknown"):
                await self._write_back(
                    data_id,
                    None,
                    STATUS_UNSUPPORTED,
                    "暂不支持 OFD/未知格式，请转换为 PDF 后重新提交",
                )
                self._store.mark_done(data_id, file_key, engine="none")
                return
            engine_result = await self._recognize(path, ftype)
            inv = extract(engine_result)
            status = STATUS_OK if not inv.issues else STATUS_WARN
            remark = self._build_remark(inv, task.get("file_count", 1))
            await self._write_back(data_id, inv, status, remark)
            self._store.mark_done(data_id, file_key, engine=engine_result.engine)
            log.info(
                "识别完成 data_id=%s engine=%s status=%s 明细=%d",
                data_id,
                engine_result.engine,
                status,
                len(inv.items),
            )
        except NoTextLayerError:
            # OCR_ENGINE=pdf_text 时扫描件无兜底
            await self._write_back(
                data_id,
                None,
                STATUS_FAIL,
                "扫描件 PDF 且未启用 OCR（OCR_ENGINE=pdf_text）",
            )
            self._store.mark_done(data_id, file_key, engine="none")
        except RecognitionError as e:
            await self._write_back(data_id, None, STATUS_FAIL, str(e)[:500])
            self._store.mark_done(data_id, file_key, engine="none")
        finally:
            if not self._s.keep_files:
                path.unlink(missing_ok=True)

    async def _recognize(self, path: Path, ftype: str):
        if ftype == "xml":
            return await self._xml.recognize(path)
        if ftype == "image":
            return await self._paddle.recognize(path)
        # pdf：文本层优先，无文本层按配置兜底 OCR
        if self._s.ocr_engine in ("auto", "pdf_text"):
            try:
                return await self._pdf.recognize(path)
            except NoTextLayerError:
                if self._s.ocr_engine == "pdf_text":
                    raise
                log.info("PDF 无文本层，转 OCR: %s", path.name)
        return await self._paddle.recognize(path)

    async def _download(self, url: str, name: str) -> Path:
        suffix = Path(name).suffix[:10] or ".bin"
        dst = self._tmp_dir / f"{uuid.uuid4().hex}{suffix}"
        try:
            async with (
                httpx.AsyncClient(
                    timeout=self._s.download_timeout, follow_redirects=True
                ) as client,
                client.stream("GET", url) as resp,
            ):
                if resp.status_code >= 400:
                    raise RetryableError(f"附件下载失败: HTTP {resp.status_code}")
                content = await resp.aread()  # 发票文件通常 < 10MB，整体读入内存
        except httpx.HTTPError as e:
            raise RetryableError(f"附件下载网络错误: {e}") from e
        await asyncio.to_thread(dst.write_bytes, content)
        return dst

    def _build_remark(self, inv: InvoiceData, file_count: int) -> str:
        parts = list(inv.issues)
        if inv.multi_rate:
            parts.append("多税率发票，建议线下报销")
        if file_count > 1:
            parts.append(f"附件含 {file_count} 个文件，仅识别第一个")
        return "；".join(parts)

    async def _write_back(
        self, data_id: str, inv: InvoiceData | None, status: str, remark: str
    ) -> None:
        body = build_data_body(inv, self._fmap, status, remark)
        log.info(
            "回写 data_id=%s status=%s 报文字段数=%d 子表单配置=%s 明细行数=%d",
            data_id,
            status,
            len(body),
            bool(self._fmap.subform()),
            len(inv.items) if inv else 0,
        )
        await self._jdy.update_record(data_id, body)

    async def _safe_status(self, data_id: str, status: str, remark: str) -> None:
        """尽力回写状态（如「识别中」），失败不阻断主流程。"""
        try:
            await self._write_back(data_id, None, status, remark)
        except Exception as e:  # noqa: BLE001 尽力而为，任何失败都不阻断主流程
            log.warning("状态回写失败 data_id=%s status=%s: %s", data_id, status, e)
