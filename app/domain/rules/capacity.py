"""容量判定：已选人数 ≥ 容量即满。"""

from __future__ import annotations

from app.domain.graph.query import GraphQuery

from .conflict import Conflict


def check_capacity(graph: GraphQuery, offering: dict) -> Conflict | None:
    if offering["enrolled"] < offering["capacity"]:
        return None
    return Conflict(
        type="capacity",
        code="CAPACITY_FULL",
        offering=offering["id"],
        msg=f"{offering['course_name']}{offering['code']}班已满（{offering['enrolled']}/{offering['capacity']}）",
        basis=[f"容量记录：{offering['code']} capacity={offering['capacity']}，enrolled={offering['enrolled']}"],
        pending=["是否有扩容计划须教务确认"],
    )
