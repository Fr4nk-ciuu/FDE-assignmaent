"""时段与教室冲突判定：同一星期同一节次即冲突。"""

from __future__ import annotations

from app.domain.graph.query import GraphQuery

from .conflict import Conflict


def _clash(a: dict, b: dict) -> bool:
    """两个开课班是否有重叠节次。"""
    if not a.get("slot") or not b.get("slot"):
        return False
    wa, pa = a["slot"].split("-")[0], set(a["slot"].split("-")[1:])
    wb, pb = b["slot"].split("-")[0], set(b["slot"].split("-")[1:])
    return wa == wb and bool(pa & pb)


def check_timeslots(graph: GraphQuery, requested: list[dict], current: list[dict]) -> list[Conflict]:
    """拟选之间两两比对，再与当前已选比对；每对冲突只报一次，挂在拟选的那个班上。"""
    out: list[Conflict] = []
    seen: set[tuple[str, str]] = set()

    def report(a: dict, b: dict, with_current: bool) -> None:
        key = tuple(sorted((a["code"], b["code"])))
        if key in seen:
            return
        seen.add(key)
        out.append(Conflict(
            type="timeslot",
            code="TIMESLOT_CLASH",
            offering=a["id"],
            msg=f"{a['course_name']}与{b['course_name']}同在{_fmt_slot(a['slot'])}",
            basis=[f"时段记录：{a['course_name']}={a['slot']}；{b['course_name']}={b['slot']}" + ("（当前已选）" if with_current else "")],
            extra={"clash_with": b["code"], "slot": a["slot"], "with_current": with_current},
        ))

    for i, a in enumerate(requested):
        for b in requested[i + 1:]:
            if _clash(a, b):
                report(a, b, False)
    for a in requested:
        for b in current:
            if _clash(a, b):
                report(a, b, True)
    return out


def _fmt_slot(slot: str) -> str:
    wd, *ps = slot.split("-")
    return f"周{'一二三四五六日'[int(wd) - 1]}{'-'.join(ps)}节"
