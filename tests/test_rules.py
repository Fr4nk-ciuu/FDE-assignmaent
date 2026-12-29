"""规则引擎单测：判定层是纯函数，结论与模型无关。"""

from __future__ import annotations

import pytest

from app.domain.graph.query import GraphQuery
from app.domain.rules import Conflict, evaluate
from app.domain.rules.capacity import check_capacity
from app.domain.rules.prereq import check_prereq
from app.domain.rules.room import check_room_state
from app.domain.rules.rule_version import check_rule_versions
from app.domain.rules.timetable import check_timeslots
from tests.conftest import A, B, C

ON_DATE = "2026-03-02"


@pytest.fixture
def g(store) -> GraphQuery:
    return GraphQuery(store)


# ---------- 先修闭包 ----------
def test_prereq_closure_is_transitive(g):
    assert set(g.store.prereq_closure("course:CS202")) == {"course:CS201", "course:CS101"}


def test_prereq_met(g):
    assert check_prereq(g, g.offering("offering:DS-01"), g.passed_courses(A)) is None


def test_prereq_missing_marks_retake_as_pending(g):
    c = check_prereq(g, g.offering("offering:DS-01"), g.passed_courses(B))
    assert c.code == "PREREQ_NOT_MET"
    assert c.extra["missing"] == ["course:CS101"]
    assert c.extra["missing_status"] == ["未通过"]
    assert c.pending == ["重修记录是否计入"]
    assert any("2024-CS-3.2.1" in b for b in c.basis)


def test_prereq_indirect_missing(g):
    c = check_prereq(g, g.offering("offering:OS-01"), g.passed_courses(A))
    # A 已通过 CS101，间接先修只缺 CS201（闭包正确展开，已修的不再报）
    assert c.extra["missing"] == ["course:CS201"]


# ---------- 时段 ----------
def test_timeslot_clash_between_requested(g):
    cs = check_timeslots(g, [g.offering("offering:OS-01"), g.offering("offering:CN-01")], [])
    assert len(cs) == 1 and cs[0].code == "TIMESLOT_CLASH"
    assert cs[0].extra["clash_with"] == "CN-01" and cs[0].extra["slot"] == "3-5-6"


def test_timeslot_clash_with_current_enrollment(g):
    cs = check_timeslots(g, [g.offering("offering:PF-01")], [g.offering("offering:DS-02")])
    assert len(cs) == 1 and cs[0].extra["with_current"] is True


def test_no_timeslot_clash(g):
    assert check_timeslots(g, [g.offering("offering:OS-02"), g.offering("offering:CN-01")], []) == []


# ---------- 容量 / 场地 ----------
def test_capacity_full(g):
    c = check_capacity(g, g.offering("offering:AI-01"))
    assert c.code == "CAPACITY_FULL" and "60/60" in c.msg


def test_capacity_available(g):
    assert check_capacity(g, g.offering("offering:DS-01")) is None


def test_room_state_missing_is_manual(g):
    c = check_room_state(g, g.offering("offering:PF-03"), ON_DATE)
    assert c.code == "ROOM_STATE_MISSING" and c.manual is True
    assert c.pending == ["场地占用状态未同步"]


def test_room_state_free(g):
    assert check_room_state(g, g.offering("offering:DS-01"), ON_DATE) is None


def test_room_state_of_other_date_is_not_reused(g):
    """场地状态必须按判定日过滤：拿其他日期的 free 冒充当天结论是不允许的。"""
    room_id = g.offering("offering:DS-01")["room_id"]
    assert g.room_state(room_id, ON_DATE) == "free"
    assert g.room_state(room_id, "2026-03-03") is None


# ---------- 规则版本（异常路径 C） ----------
def test_rule_version_conflict_attaches_both_versions(g):
    cs = check_rule_versions(g, g.offering("offering:DM-01"), ON_DATE)
    assert len(cs) == 1 and cs[0].code == "RULE_VERSION_CONFLICT" and cs[0].manual
    assert len(cs[0].extra["versions"]) == 2
    assert all("须质量专员裁定" in p for p in cs[0].pending)


def test_rule_version_single_version_passes(g):
    assert check_rule_versions(g, g.offering("offering:DS-01"), ON_DATE) == []


# ---------- 整体编排 ----------
def test_evaluate_double_conflict(g):
    cs = evaluate(g, ["offering:OS-01", "offering:CN-01"], A, ON_DATE)
    codes = sorted(c.code for c in cs)
    assert codes == ["PREREQ_NOT_MET", "PREREQ_NOT_MET", "TIMESLOT_CLASH"]
    assert all(isinstance(c, Conflict) for c in cs)
    assert not any(c.manual for c in cs)


def test_evaluate_clean(g):
    assert evaluate(g, ["offering:DS-01"], A, ON_DATE) == []


def test_evaluate_order_version_room_prereq_capacity(g):
    cs = evaluate(g, ["offering:DM-01"], C, ON_DATE)
    assert [c.code for c in cs] == ["RULE_VERSION_CONFLICT"]


def test_evaluate_capacity_only(g):
    cs = evaluate(g, ["offering:AI-01"], C, ON_DATE)
    assert [c.code for c in cs] == ["CAPACITY_FULL"]


def test_rule_conclusions_do_not_depend_on_pii(store):
    # 同样拟选，换一个学生（已修不同）结论不同，但只依赖"是否通过"，不依赖分数
    g = GraphQuery(store)
    assert evaluate(g, ["offering:DS-01"], A, ON_DATE) == []
    assert [c.code for c in evaluate(g, ["offering:DS-01"], B, ON_DATE)] == ["PREREQ_NOT_MET"]
