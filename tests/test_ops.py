"""运行可靠性回归：请求超时、数据保留、指标口径与交接单编号。"""

from __future__ import annotations

import asyncio
import json

from app.main import RequestTimeoutMiddleware

BASE = {"student_ref": None, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"],
        "open_items": "场地待核", "owner": "唐映秋"}


def _post(client, a):
    return client.post("/api/v1/handoff", headers={"Authorization": "Bearer dev-scheduler"},
                       json={**BASE, "student_ref": a})


def test_health_exposes_timeout_and_retention(env):
    client, app = env
    d = client.get("/health").json()["data"]
    assert app.state.settings.retention_days == 90
    assert d["request_timeout_s"] == 5 and d["retention_days"] == 90


def test_request_timeout_middleware_returns_504():
    async def slow_app(scope, receive, send):
        await asyncio.sleep(1)

    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    mw = RequestTimeoutMiddleware(slow_app, timeout_s=0.01)
    asyncio.run(mw({"type": "http", "path": "/slow"}, receive, send))
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 504
    assert json.loads(sent[1]["body"])["error"]["code"] == "UPSTREAM_TIMEOUT"


def test_purge_expired_removes_only_records_beyond_retention(store):
    old = "2020-01-01T00:00:00Z"
    with store.conn() as c:
        c.execute("INSERT INTO audit_log(at,actor,role,resource,action,detail) VALUES (?,?,?,?,?,?)",
                  (old, "旧", "director", "r", "read", ""))
        c.execute("INSERT INTO events(at,kind,payload) VALUES (?,?,?)", (old, "old_event", "{}"))
    store.audit("顾明岚", "director", "student:abc", "scope", "DENY")
    store.record_event("precheck")
    deleted = store.purge_expired(90, now="2026-03-02T00:00:00Z")
    assert deleted["audit_log"] == 1 and deleted["events"] == 1
    assert store.event_counts().get("precheck") == 1
    with store.conn() as c:
        n = c.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"]
    assert n == 1


def test_biz_no_does_not_reuse_deleted_number(env):
    from tests.conftest import A

    client, app = env
    first = _post(client, A).json()["data"]["biz_no"]
    second = _post(client, A).json()["data"]["biz_no"]
    assert first.endswith("0001") and second.endswith("0002")
    with app.state.store.conn() as c:
        c.execute("DELETE FROM handoffs WHERE biz_no=?", (second,))
    third = _post(client, A).json()["data"]["biz_no"]
    assert third.endswith("0003")


def test_metrics_are_labelled_as_counts_not_ratios(env):
    from tests.conftest import B

    client, _ = env
    client.post("/api/v1/precheck", headers={"Authorization": "Bearer dev-student-b"},
                json={"student_ref": B, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"]})
    d = client.get("/api/v1/metrics", headers={"Authorization": "Bearer dev-director"}).json()["data"]
    assert "运营计数" in d["m5"]["name"] and "比率" in d["m5"]["note"]
    assert "计数" in d["note"]
