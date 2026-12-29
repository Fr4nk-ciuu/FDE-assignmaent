"""判定层：唯一有权给出结论的地方（技术方案 3.1）。

全部是纯函数、无副作用：输入图谱只读视图与学生快照，输出 Conflict 列表。
模型不参与判定——100% 可复现的东西不能交给概率模型（2.2 取舍理由）。
"""

from __future__ import annotations

from app.domain.graph.query import GraphQuery

from .capacity import check_capacity
from .conflict import MANUAL_REASONS, Conflict
from .prereq import check_prereq
from .room import check_room_state
from .rule_version import check_rule_versions
from .timetable import check_timeslots


def evaluate(graph: GraphQuery, offering_ids: list[str], student_ref: str, on_date: str) -> list[Conflict]:
    """对一次拟选课逐条判定。顺序：规则版本 → 场地 → 先修 → 容量 → 时段。"""
    offerings = [o for o in (graph.offering(oid) for oid in offering_ids) if o]
    passed = graph.passed_courses(student_ref)
    current = [o for o in (graph.offering(e) for e in graph.enrollments(student_ref)) if o]

    conflicts: list[Conflict] = []
    for o in offerings:
        conflicts += check_rule_versions(graph, o, on_date)
        c = check_room_state(graph, o, on_date)
        if c:
            conflicts.append(c)
        c = check_prereq(graph, o, passed)
        if c:
            conflicts.append(c)
        c = check_capacity(graph, o)
        if c:
            conflicts.append(c)
    conflicts += check_timeslots(graph, offerings, current)
    return conflicts


__all__ = ["Conflict", "MANUAL_REASONS", "evaluate"]
