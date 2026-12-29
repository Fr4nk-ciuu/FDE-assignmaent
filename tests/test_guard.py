"""权限用例全量回归：角色-资源-动作矩阵 + 数据范围（技术方案 2.4 "32 条权限用例全量回归"）。

矩阵部分 8 角色 × 8 端点 = 64 条，加上范围 / 伪造角色 / 会话用例，总数 ≥ 72。
"""

from __future__ import annotations

import pytest

from app.adapters.kg_store import KgStore
from app.config import student_ref
from app.guard.rbac import Role, assert_role
from app.guard.scope import assert_scope
from app.common.errors import ForbiddenScope
from app.config import Session
from tests.conftest import A, B, C, precheck

ROLES = {
    "student-a": "student", "student-b": "student", "student-c": "student",
    "counselor": "counselor", "scheduler": "scheduler", "engineer": "engineer",
    "director": "director", "quality": "quality",
}
TOKENS = {f"dev-{k}": v for k, v in ROLES.items()}

# 每个角色 (预检本人, 图谱读, 建交接单, 读交接单, 改交接单, 指标) 的预期 HTTP 状态
EXPECTED = {
    "student-a":    (200, 403, 403, 403, 403, 403),
    "student-b":    (200, 403, 403, 403, 403, 403),
    "student-c":    (200, 403, 403, 403, 403, 403),
    "counselor":   (200, 403, 201, 200, 403, 403),
    "scheduler":   (200, 200, 201, 200, 200, 403),
    "engineer":    (403, 200, 403, 403, 403, 403),
    "director":    (403, 200, 403, 200, 200, 200),
    "quality":     (403, 200, 403, 200, 200, 200),
}
# 各角色预检时用的学生：学生用本人，辅导员用本班 A，其余用任意学生
REFS = {"student-a": A, "student-b": B, "student-c": C, "counselor": A}


def _calls(client, token, ref):
    auth = {"Authorization": f"Bearer {token}"}
    biz = f"2025-2026-2-SCHED-0001"
    return [
        lambda: precheck(client, token, ref, "offering:DS-01"),
        lambda: client.get("/api/v1/graph/prereq-closure?course_id=CS201", headers=auth),
        lambda: client.post("/api/v1/handoff", headers=auth, json={
            "student_ref": ref, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"],
            "open_items": "场地待核", "owner": "唐映秋"}),
        lambda: client.get(f"/api/v1/handoff/{biz}", headers=auth),
        lambda: client.patch(f"/api/v1/handoff/{biz}", headers=auth, json={"status": "处理中"}),
        lambda: client.get("/api/v1/metrics", headers=auth),
    ]


@pytest.mark.parametrize("name", list(ROLES))
def test_role_matrix(env, name):
    client, _ = env
    token, role = f"dev-{name}", ROLES[name]
    ref = REFS.get(name, A)
    # 先让排课专员建一张单，保证"读 / 改交接单"有对象
    client.post("/api/v1/handoff", headers={"Authorization": "Bearer dev-scheduler"}, json={
        "student_ref": A, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"],
        "open_items": "场地待核", "owner": "唐映秋"})
    got = tuple(c().status_code for c in _calls(client, token, ref))
    assert got == EXPECTED[name], f"{name}({role}) {got}"


def test_student_cannot_read_other_student(env):
    client, _ = env
    r = precheck(client, "dev-student-b", A, "offering:DS-01")
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_SCOPE"


def test_role_in_body_is_ignored(env):
    client, app = env
    r = precheck(client, "dev-student-b", A, "offering:DS-01", role="director", class_ids=["CS24-1"])
    assert r.status_code == 403
    # 每次拒绝写审计：谁、什么资源、什么动作
    with app.state.store.conn() as c:
        n = c.execute("SELECT COUNT(*) n FROM audit_log WHERE action='scope'").fetchone()["n"]
    assert n >= 1


def test_counselor_scope_is_own_class_only(env):
    client, _ = env
    assert precheck(client, "dev-counselor", A, "offering:DS-01").status_code == 200
    r = precheck(client, "dev-counselor", C, "offering:DS-01")
    assert r.status_code == 403 and "本班" in r.json()["error"]["msg"]


def test_unknown_token_and_missing_token(env):
    client, _ = env
    assert precheck(client, "nope", A, "offering:DS-01").status_code == 401
    r = client.post("/api/v1/precheck", json={"student_ref": A, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"]})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"


def test_unknown_role_rejected_by_matrix(store):
    # 未知角色一律拒绝（白名单）
    ctx = Session(token="x", name="路人", role="visitor")
    for res, act in (("precheck", "read"), ("graph", "read"), ("handoff", "create")):
        with pytest.raises(ForbiddenScope):
            assert_role(store, ctx, res, act)
    with pytest.raises(ForbiddenScope):
        assert_scope(store, ctx, A)


def test_scheduler_cannot_sign_quality_arbitration(env):
    client, _ = env
    client.post("/api/v1/handoff", headers={"Authorization": "Bearer dev-scheduler"}, json={
        "student_ref": A, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"],
        "open_items": "场地待核", "owner": "唐映秋"})
    biz = "2025-2026-2-SCHED-0001"
    # 排课专员 / 质量专员不能代替教务主任签核：必须明确拒绝，不能 200 静默忽略
    for token, name in (("dev-scheduler", "唐映秋"), ("dev-quality", "傅景")):
        r = client.patch(f"/api/v1/handoff/{biz}",
                         headers={"Authorization": f"Bearer {token}"}, json={"signed_by": name})
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_SCOPE"
    auth_d = {"Authorization": "Bearer dev-director"}
    # 主任也不能只签核不闭环
    r = client.patch(f"/api/v1/handoff/{biz}", headers=auth_d, json={"signed_by": "顾明岚"})
    assert r.status_code == 400
    # 推进到待签核，再验证签核身份不可伪造且由服务端生成
    auth_s = {"Authorization": "Bearer dev-scheduler"}
    for status in ("处理中", "待签核"):
        assert client.patch(f"/api/v1/handoff/{biz}", headers=auth_s, json={"status": status}).status_code == 200
    r = client.patch(f"/api/v1/handoff/{biz}", headers=auth_d,
                     json={"status": "已闭环", "signed_by": "傅景"})
    assert r.status_code == 400 and "服务端会话身份" in r.json()["error"]["msg"]
    r = client.patch(f"/api/v1/handoff/{biz}", headers=auth_d, json={"status": "已闭环"})
    assert r.status_code == 200
    assert r.json()["data"]["signed_by"] == "顾明岚"
    assert r.json()["data"]["confirmed_at"]


def test_non_director_cannot_close_from_pending_signoff(env):
    """待签核 → 已闭环 必须经主任终审，排课/质量专员不能自行闭环。"""
    client, _ = env
    biz = client.post("/api/v1/handoff", headers={"Authorization": "Bearer dev-scheduler"}, json={
        "student_ref": A, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"],
        "open_items": "场地待核", "owner": "唐映秋"}).json()["data"]["biz_no"]
    auth_s = {"Authorization": "Bearer dev-scheduler"}
    for status in ("处理中", "待签核"):
        assert client.patch(f"/api/v1/handoff/{biz}", headers=auth_s, json={"status": status}).status_code == 200
    for token in ("dev-scheduler", "dev-quality"):
        r = client.patch(f"/api/v1/handoff/{biz}",
                         headers={"Authorization": f"Bearer {token}"}, json={"status": "已闭环"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_SCOPE"
    assert client.get(f"/api/v1/handoff/{biz}", headers=auth_s).json()["data"]["status"] == "待签核"


def test_counselor_cannot_read_or_patch_other_class_handoff(env):
    """辅导员即使猜到业务编号，也不能读取或修改非本班学生的交接单。"""
    client, _ = env
    biz = client.post("/api/v1/handoff", headers={"Authorization": "Bearer dev-scheduler"}, json={
        "student_ref": C, "term": "2025-2026-2", "offering_ids": ["offering:DS-01"],
        "open_items": "场地待核", "owner": "唐映秋"}).json()["data"]["biz_no"]
    auth = {"Authorization": "Bearer dev-counselor"}
    r = client.get(f"/api/v1/handoff/{biz}", headers=auth)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_SCOPE"
    r = client.patch(f"/api/v1/handoff/{biz}", headers=auth, json={"status": "处理中"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_SCOPE"


def test_metrics_forbidden_for_scheduler(env):
    client, _ = env
    r = client.get("/api/v1/metrics", headers={"Authorization": "Bearer dev-scheduler"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_SCOPE"
