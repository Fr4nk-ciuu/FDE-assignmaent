"""图谱只读查询（技术方案 3.1 图谱层）。

只做遍历与取事实，不下结论；结论只由 domain/rules 给出。
"""

from __future__ import annotations

from typing import Any

from app.adapters.kg_store import KgStore


class GraphQuery:
    def __init__(self, store: KgStore, stale_minutes: int = 15) -> None:
        self.store = store
        self.stale_minutes = stale_minutes

    # ---------- 节点 ----------
    def node(self, node_id: str) -> dict[str, Any] | None:
        return self.store.node(node_id)

    def course(self, course_id: str) -> dict[str, Any] | None:
        return self.store.node(course_id)

    def course_name(self, course_id: str) -> str:
        n = self.store.node(course_id)
        return n["props"]["name"] if n else course_id

    def all_course_names(self) -> set[str]:
        """全库课程名，供 grounding 校验判断"是否提到了事实里没有的课程"。"""
        import json

        with self.store.conn() as c:
            rows = c.execute("SELECT props FROM nodes WHERE type='Course'").fetchall()
        return {json.loads(r["props"])["name"] for r in rows}

    def offering_ids(self) -> list[str]:
        with self.store.conn() as c:
            rows = c.execute("SELECT id FROM nodes WHERE type='Offering'").fetchall()
        return [r["id"] for r in rows]

    # ---------- 开课班 ----------
    def offering(self, offering_id: str) -> dict[str, Any] | None:
        """把开课班及其课程 / 时段 / 教室拼成一张只读视图。"""
        n = self.store.node(offering_id)
        if not n or n["type"] != "Offering":
            return None
        p = n["props"]
        slot_edges = self.store.out_edges(offering_id, "AT_SLOT")
        room_edges = self.store.out_edges(offering_id, "HELD_IN")
        slot = slot_edges[0]["dst"].split(":", 1)[1] if slot_edges else None
        room_id = room_edges[0]["dst"] if room_edges else None
        return {
            "id": offering_id,
            "code": offering_id.split(":", 1)[1],
            "course_id": p["course"],
            "course_code": p["course"].split(":", 1)[1],
            "course_name": self.course_name(p["course"]),
            "capacity": int(p.get("capacity", 0)),
            "enrolled": int(p.get("enrolled", 0)),
            "term": p.get("term"),
            "slot": slot,
            "room_id": room_id,
            "room_name": room_id.split(":", 1)[1] if room_id else None,
        }

    def offerings_of_course(self, course_id: str) -> list[dict[str, Any]]:
        out = []
        for e in self.store.out_edges(course_id, "OFFERED_AS"):
            o = self.offering(e["dst"])
            if o:
                out.append(o)
        return sorted(out, key=lambda x: x["code"])

    def slot_period_set(self, slot: str | None) -> set[tuple[int, int]]:
        """'3-5-6' -> {(3,5),(3,6)}；同一星期同一节次即冲突。"""
        if not slot:
            return set()
        weekday, *periods = slot.split("-")
        return {(int(weekday), int(p)) for p in periods}

    def clause_ids_of(self, course_id: str) -> list[str]:
        out = []
        for e in self.store.out_edges(course_id, "GOVERNED_BY"):
            out.append(e["dst"].split(":", 1)[1])
        return out

    # ---------- 场地状态（异常路径 A） ----------
    def room_state(self, room_id: str | None, on_date: str) -> str | None:
        """返回判定日当天的场地状态；其他日期或缺日期记录均视为状态缺失。"""
        if not room_id:
            return None
        for e in self.store.in_edges(room_id, "ROOM_STATE_OF"):
            src = self.store.node(e["src"])
            if src and src["props"].get("on_date") == on_date:
                return src["props"].get("state")
        return None

    # ---------- 学生快照（只读，student_ref 为盐化哈希） ----------
    def student_profile(self, student_ref: str) -> dict[str, Any] | None:
        return self.store.student_profile(student_ref)

    def passed_courses(self, student_ref: str) -> dict[str, bool]:
        return self.store.student_records(student_ref)

    def enrollments(self, student_ref: str) -> list[str]:
        return self.store.enrollments(student_ref)

    # ---------- 版本与新鲜度 ----------
    def data_version(self) -> str | None:
        return self.store.snapshot_state(self.stale_minutes)["data_version"]

    def snapshot_state(self) -> dict[str, Any]:
        return self.store.snapshot_state(self.stale_minutes)
