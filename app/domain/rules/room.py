"""场地状态校验（业务机会 O1 / 异常路径 A）。

场地状态不在教务系统内（秦芮），所以：
  - 没有记录  -> 不出建议，只出"请人工核对"，计入 M5
  - 非 free   -> 维护 / 占用中，暂停建议转人工
"""

from __future__ import annotations

from app.domain.graph.query import GraphQuery

from .conflict import Conflict


def check_room_state(graph: GraphQuery, offering: dict, on_date: str) -> Conflict | None:
    state = graph.room_state(offering["room_id"], on_date)
    if state == "free":
        return None
    if state is None:
        return Conflict(
            type="room_state",
            code="ROOM_STATE_MISSING",
            offering=offering["id"],
            msg=f"{offering['course_name']}{offering['code']}班所在{offering['room_name']}无场地状态记录，数据待刷新，请人工核对",
            basis=[f"场地记录：room={offering['room_name']}，状态=（无记录）"],
            pending=["场地占用状态未同步"],
            manual=True,
        )
    return Conflict(
        type="room_state",
        code="ROOM_STATE_ABNORMAL",
        offering=offering["id"],
        msg=f"{offering['course_name']}{offering['code']}班所在{offering['room_name']}状态为{state}，已暂停建议，请人工核对",
        basis=[f"场地记录：room={offering['room_name']}，状态={state}"],
        pending=["场地可用性须场地管理方确认"],
        manual=True,
    )
