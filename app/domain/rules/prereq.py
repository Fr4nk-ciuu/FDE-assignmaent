"""先修闭包判定（技术方案 4.3 递归 CTE）。

口径：先修闭包 = 直接 + 间接先修；"已通过即满足"。未通过 / 未修都算缺失。
"""

from __future__ import annotations

from app.domain.graph.query import GraphQuery

from .conflict import Conflict


def check_prereq(graph: GraphQuery, offering: dict, passed: dict[str, bool]) -> Conflict | None:
    closure = graph.store.prereq_closure(offering["course_id"])
    missing = [c for c in closure if not passed.get(c, False)]
    if not missing:
        return None
    course = offering["course_name"]
    failed = [c for c in missing if c in passed]  # 修过但未通过 -> 重修是否计入待确认
    names = "、".join(graph.course_name(c) for c in missing)
    basis = [f"先修要求：{course} ← {names}"]
    basis += [f"已修课程：{graph.course_name(c)}—{'未通过' if c in failed else '未修'}" for c in missing]
    clause = graph.clause_ids_of(offering["course_id"])
    basis += [f"条款：{c}" for c in clause]
    pending = ["重修记录是否计入"] if failed else []
    return Conflict(
        type="prerequisite",
        code="PREREQ_NOT_MET",
        offering=offering["id"],
        msg=f"{course}要求先修{('、'.join(graph.course_name(c) for c in missing))}，尚未通过",
        basis=basis,
        pending=pending,
        extra={"missing": missing, "missing_status": ["未通过" if c in failed else "未修" for c in missing]},
    )
