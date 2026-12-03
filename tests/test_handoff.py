"""交接单：五要素必填、状态流转、退回原因码、签核边界。"""

from __future__ import annotations

import pytest

from tests.conftest import A, B, C

BASE = {"student_ref": A, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"],
        "open_items": "场地占用状态未同步", "owner": "唐映秋"}


def _post(client, token, **over):
    return client.post("/api/v1/handoff", headers={"Authorization": f"Bearer {token}"}, json={**BASE, **over})


def _patch(client, token, biz_no, body):
    return client.patch(f"/api/v1/handoff/{biz_no}", headers={"Authorization": f"Bearer {token}"}, json=body)


def test_create_requires_open_items(env):
    client, _ = env
    r = _post(client, "dev-scheduler", open_items="   ")
    assert r.status_code == 400 and "未解决事项" in r.json()["error"]["msg"]


def test_create_requires_owner(env):
    client, _ = env
    r = _post(client, "dev-scheduler", owner="")
    assert r.status_code == 400 and "接手人" in r.json()["error"]["msg"]


def test_create_has_five_elements(env):
    client, _ = env
    r = _post(client, "dev-scheduler")
    assert r.status_code == 201
    h = r.json()["data"]
    assert h["biz_no"] == "2025-2026-2-SCHED-0001"
    assert all(h[k] for k in ("doc_version", "status", "open_items", "owner"))
    assert h["status"] == "待核实" and h["registered_at"]


def test_biz_no_is_per_role(env):
    client, _ = env
    _post(client, "dev-scheduler")
    h = _post(client, "dev-counselor", student_ref=B).json()["data"]
    assert h["biz_no"] == "2025-2026-2-COUN-0001"


def test_status_flow_and_reject_code(env):
    client, _ = env
    biz = _post(client, "dev-scheduler").json()["data"]["biz_no"]
    assert _patch(client, "dev-scheduler", biz, {"status": "处理中"}).status_code == 200
    assert _patch(client, "dev-scheduler", biz, {"status": "待签核"}).json()["data"]["status"] == "待签核"
    # 退回原因码必填，否则 M3 返工率不可计算
    r = _patch(client, "dev-scheduler", biz, {"status": "退回"})
    assert r.status_code == 400 and "退回原因码" in r.json()["error"]["msg"]
    r = _patch(client, "dev-scheduler", biz, {"status": "退回", "reject_reason_code": "场地待核"})
    assert r.status_code == 200 and r.json()["data"]["reject_reason_code"] == "场地待核"


def test_invalid_status_jump(env):
    client, _ = env
    biz = _post(client, "dev-scheduler").json()["data"]["biz_no"]
    r = _patch(client, "dev-scheduler", biz, {"status": "已闭环"})
    assert r.status_code == 400


def test_unknown_handoff(env):
    client, _ = env
    r = client.get("/api/v1/handoff/NOPE-0001", headers={"Authorization": "Bearer dev-scheduler"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"


def test_summary_line_has_five_elements(env):
    client, _ = env
    h = _post(client, "dev-scheduler").json()["data"]
    parts = h["summary"].split("｜")
    assert len(parts) == 5 and parts[0] == h["biz_no"] and parts[4] == h["owner"]
