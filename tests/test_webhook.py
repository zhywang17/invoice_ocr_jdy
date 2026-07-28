"""Webhook 接收端测试：鉴权/防循环/幂等/管理接口。"""

from __future__ import annotations

import httpx
import pytest

from app.main import create_app
from app.store import TaskStore


def make_payload(fmap, *, op="data_create", data_id="d1", status=None, files=None):
    data = {"_id": data_id, fmap.status: status}
    if files is not None:
        data[fmap.file] = files
    return {"op": op, "opTime": 1753000000000, "data": data}


@pytest.fixture()
async def client(settings):
    app = create_app(settings, start_worker=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as c:
        yield c


class TestWebhook:
    async def test_wrong_secret_404(self, client):
        resp = await client.post("/webhook/jdy/wrong", json={})
        assert resp.status_code == 404

    async def test_valid_create_queued(self, client, fmap, settings):
        payload = make_payload(
            fmap,
            files=[
                {"name": "发票.pdf", "url": "https://files.example.com/abc123?token=x"}
            ],
        )
        resp = await client.post("/webhook/jdy/s3cret-path", json=payload)
        assert resp.status_code == 200
        assert resp.json()["data"]["queued"] is True

    async def test_duplicate_not_queued(self, client, fmap):
        payload = make_payload(
            fmap,
            files=[
                {"name": "发票.pdf", "url": "https://files.example.com/abc123?token=x"}
            ],
        )
        await client.post("/webhook/jdy/s3cret-path", json=payload)
        resp = await client.post("/webhook/jdy/s3cret-path", json=payload)
        assert resp.json()["data"]["queued"] is False

    async def test_same_name_different_file_queued(self, client, fmap):
        p1 = make_payload(
            fmap,
            files=[
                {"name": "发票.pdf", "url": "https://files.example.com/aaa?token=1"}
            ],
        )
        p2 = make_payload(
            fmap,
            files=[
                {"name": "发票.pdf", "url": "https://files.example.com/bbb?token=2"}
            ],
        )
        await client.post("/webhook/jdy/s3cret-path", json=p1)
        resp = await client.post("/webhook/jdy/s3cret-path", json=p2)
        assert resp.json()["data"]["queued"] is True

    async def test_update_op_ignored(self, client, fmap):
        payload = make_payload(
            fmap, op="data_update", files=[{"name": "a.pdf", "url": "https://x/1"}]
        )
        resp = await client.post("/webhook/jdy/s3cret-path", json=payload)
        assert resp.status_code == 200
        assert "ignored" in resp.json()["msg"]

    async def test_processed_status_ignored(self, client, fmap):
        """防循环：识别状态已是「识别成功」的数据不再处理。"""
        payload = make_payload(
            fmap, status="识别成功", files=[{"name": "a.pdf", "url": "https://x/1"}]
        )
        resp = await client.post("/webhook/jdy/s3cret-path", json=payload)
        assert "ignored" in resp.json()["msg"]

    async def test_no_file_ignored(self, client, fmap):
        resp = await client.post(
            "/webhook/jdy/s3cret-path", json=make_payload(fmap, files=None)
        )
        assert "ignored" in resp.json()["msg"]

    async def test_file_dict_wrapped(self, client, fmap):
        payload = make_payload(
            fmap, data_id="d2", files={"name": "a.pdf", "url": "https://x/single1"}
        )
        resp = await client.post("/webhook/jdy/s3cret-path", json=payload)
        assert resp.json()["data"]["queued"] is True


class TestAdmin:
    async def test_tasks_requires_token(self, client):
        resp = await client.get("/tasks")
        assert resp.status_code == 401

    async def test_tasks_list_and_retry(self, client, fmap, settings):
        payload = make_payload(
            fmap,
            files=[{"name": "发票.pdf", "url": "https://files.example.com/abc123?t=1"}],
        )
        await client.post("/webhook/jdy/s3cret-path", json=payload)
        headers = {"X-Admin-Token": "adm-token"}
        resp = await client.get("/tasks", headers=headers)
        assert resp.status_code == 200
        tasks = resp.json()["tasks"]
        assert len(tasks) == 1
        assert tasks[0]["data_id"] == "d1"
        assert tasks[0]["status"] == "pending"

        resp = await client.post("/tasks/d1/retry", headers=headers)
        assert resp.json()["retried"] is True

        resp = await client.post("/tasks/not-exist/retry", headers=headers)
        assert resp.status_code == 404

    async def test_healthz(self, client):
        resp = await client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


class TestStore:
    def test_crud_and_recovery(self, settings):
        store = TaskStore(f"{settings.data_dir}/tasks.db")
        assert store.create("d1", "k1", "a.pdf", "https://u/1") is True
        assert store.create("d1", "k1", "a.pdf", "https://u/1") is False  # 幂等
        store.mark_processing("d1", "k1")
        assert store.attempts("d1", "k1") == 1
        assert len(store.unfinished()) == 1  # processing 也算未完成（崩溃恢复）
        store.note_retry("d1", "k1", "网络错误")
        store.mark_done("d1", "k1", engine="pdf_text")
        assert store.unfinished() == []
        assert store.get("d1")["engine"] == "pdf_text"
        store.reset("d1")
        assert store.attempts("d1", "k1") == 0
