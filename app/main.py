"""FastAPI 应用装配：uvicorn --factory app.main:create_app"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request

from .config import Settings, load_field_map
from .jdy_client import JdyClient
from .store import TaskStore
from .webhook import create_webhook_router
from .worker import Worker


def create_app(settings: Settings | None = None, start_worker: bool = True) -> FastAPI:
    settings = settings or Settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    fmap = load_field_map(settings.field_map_file)
    store = TaskStore(Path(settings.data_dir) / "tasks.db")
    jdy = JdyClient(settings)
    worker = Worker(settings, fmap, store, jdy)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_worker:
            await worker.start()
        yield
        await worker.stop()
        await jdy.close()

    app = FastAPI(title="简道云发票识别API", lifespan=lifespan)
    app.include_router(create_webhook_router(settings, fmap, worker))

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "queue": worker.queue_size}

    def _admin_auth(request: Request) -> None:
        token = request.headers.get("X-Admin-Token", "")
        if not settings.admin_token or token != settings.admin_token:
            raise HTTPException(status_code=401, detail="无效的管理令牌")

    @app.get("/tasks")
    async def list_tasks(request: Request, status: str | None = None, limit: int = 100):
        _admin_auth(request)
        return {"tasks": store.list(status=status, limit=limit)}

    @app.post("/tasks/{data_id}/retry")
    async def retry_task(data_id: str, request: Request):
        _admin_auth(request)
        ok = await worker.retry(data_id)
        if not ok:
            raise HTTPException(status_code=404, detail="任务不存在")
        return {"retried": True}

    return app
