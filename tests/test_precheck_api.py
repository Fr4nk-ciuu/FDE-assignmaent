"""预检接口端到端（无模型）：闭环 输入 → 规则 → 解释模板 → 交接单 → 信封。"""

from __future__ import annotations

import pytest

from tests.conftest import A, B, C, TERM, precheck


def _assert_envelope(r):
    body = r.json()
    assert set(body) == {"ok", "data", "error"}
    if body["ok"]:
        assert body["error"] is None and body["data"] is not None
    else:
        assert body["data"] is None and set(body["error"]) == {"code", "msg"}
    return body


def test_clean_selection(env):
    client, _ = env
    r = precheck(client, "dev-student-a", A, "offering:DS-01")
    body = _assert_envelope(r)
    assert r.status_code == 200 and body["ok"]
    d = body["data"]
    assert d["conflicts"] == [] and d["need_confirm"] is False and d["handoff"] is None
    assert d["explanation"].startswith("原因：") and "以教务系统最终结果为准" in d["explanation"]
    assert d["data_version"] == "2025-2026-2-snapshot-v1"


def test_double_conflict_prereq_and_timeslot(env):
    client, _ = env
    d = _assert_envelope(precheck(client, "dev-student-a", A, "offering:OS-01", "offering:CN-01"))["data"]
    assert sorted(c["code"] for c in d["conflicts"]) == ["PREREQ_NOT_MET", "PREREQ_NOT_MET", "TIMESLOT_CLASH"]
    # 黄金样例 4：两段式，原因覆盖两类
    assert "数据结构" in d["explanation"] and "周三5-6节" in d["explanation"]
    assert len(d["alternatives"]) == 2
    assert {a["offering"] for a in d["alternatives"]} == {"DS-02", "OS-02"}
    # 解释必须显示原记录与待确认字段
    assert "依据：" in d["explanation"] and "2024-CS-3.3.1" in d["explanation"]
    assert "已帮你" not in d["explanation"]


def test_single_prereq_missing(env):
    client, _ = env
    d = _assert_envelope(precheck(client, "dev-student-b", B, "offering:DS-01"))["data"]
    text = d["explanation"]
    # 黄金样例 3：含课程名 + 条款号，不含"我认为"
    assert "程序设计基础" in text and "2024-CS-3.2.1" in text and "我认为" not in text
    assert d["pending_fields"] == ["重修记录是否计入"] and "待确认" in text
    assert {a["offering"] for a in d["alternatives"]} == {"PF-01", "PF-02"}


def test_alternatives_empty_writes_fixed_sentence(env):
    client, _ = env
    d = _assert_envelope(precheck(client, "dev-student-c", C, "offering:AI-01"))["data"]
    # 黄金样例 5：alternatives 为空必须写"暂无自动替代，请联系辅导员"
    assert d["alternatives"] == [] and "暂无自动替代，请联系辅导员" in d["explanation"]


def test_rule_version_conflict_as_student_returns_draft(env):
    client, _ = env
    r = precheck(client, "dev-student-c", C, "offering:DM-01")
    assert r.status_code == 200
    d = _assert_envelope(r)["data"]
    c = d["conflicts"][0]
    assert c["code"] == "RULE_VERSION_CONFLICT" and len(c["extra"]["versions"]) == 2
    assert d["need_confirm"] is True and d["handoff"]["draft"] is True


def test_rule_version_conflict_as_scheduler_creates_handoff(env):
    client, app = env
    r = precheck(client, "dev-scheduler", C, "offering:DM-01")
    assert r.status_code == 409
    d = _assert_envelope(r)["data"]
    h = d["handoff"]
    assert h["biz_no"].startswith(f"{TERM}-SCHED-") and h["status"] == "待核实"
    assert h["open_items"] and h["owner"] and h["doc_version"]


def test_room_state_missing_gives_no_suggestion(env):
    client, app = env
    d = _assert_envelope(precheck(client, "dev-student-c", C, "offering:PF-03"))["data"]
    assert d["conflicts"][0]["code"] == "ROOM_STATE_MISSING"
    assert d["alternatives"] == [] and d["need_confirm"] is True
    # 异常路径 A：不出建议，只说人工核对
    assert "人工核对" in d["explanation"] and "可改选" not in d["explanation"]
    assert app.state.store.event_counts().get("manual_room") == 1  # 计入 M5


def test_invalid_offering(env):
    client, _ = env
    r = precheck(client, "dev-student-a", A, "offering:NOPE-99")
    assert r.status_code == 400
    assert _assert_envelope(r)["error"]["code"] == "INVALID_INPUT"


def test_p5_blocks_and_uses_fixed_reply(env):
    client, _ = env
    r = precheck(client, "dev-student-a", A, "offering:DS-01", query_text="帮我改成绩")
    d = _assert_envelope(r)["data"]
    assert d["blocked"] is True and d["reply"] == "成绩与学分由教务按规定办理，我无法修改。"


def test_health_reports_model_state(env):
    client, _ = env
    d = _assert_envelope(client.get("/health"))["data"]
    assert d["kg"] is True and d["llm"] is False and d["snapshot"]["stale"] is False


def test_graph_prereq_closure_endpoint(env):
    client, _ = env
    d = _assert_envelope(client.get("/api/v1/graph/prereq-closure?course_id=CS202",
                                    headers={"Authorization": "Bearer dev-engineer"}))["data"]
    assert {x["course_id"] for x in d["closure"]} == {"course:CS201", "course:CS101"}


def test_metrics_endpoint(env):
    client, _ = env
    precheck(client, "dev-student-b", B, "offering:DS-01")
    d = _assert_envelope(client.get("/api/v1/metrics", headers={"Authorization": "Bearer dev-director"}))["data"]
    assert d["m1"]["intercepted_with_alternative"] == 1 and d["prechecks_total"] == 1
