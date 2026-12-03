"""快照装载器：把三套"并行系统"的只读数据装进 kg.db。

试点期用一个专业（计算机科学与技术 2024 级）的合成数据模拟教务 / 学籍 / 场地系统的只读拉取，
真实接入时由 adapters/edu_client / sis_client / room_client 替换本文件的数据来源，
图谱表结构与规则引擎不变。

数据口径（技术方案 4.1）：
  节点 8 类：Course / Offering / Teacher / Room / TimeSlot / RoomState / RuleClause / Major
  边 9 类：PREREQUISITE_OF / CO_REQUISITE_OF / OFFERED_AS / HELD_IN / AT_SLOT / TAUGHT_BY /
          ROOM_STATE_OF / BELONGS_TO / GOVERNED_BY
"""

from __future__ import annotations

from app.adapters.kg_store import KgStore, utcnow_iso
from app.config import student_ref

VERSION = "2025-2026-2-snapshot-v1"
TERM = "2025-2026-2"

# 场地状态的"当天"日期：规则版本与场地状态都按学期中的某一天判定
ON_DATE = "2026-03-02"

_COURSES = {
    "CS101": ("程序设计基础", 4),
    "CS201": ("数据结构", 4),
    "CS202": ("操作系统", 4),
    "CS203": ("计算机网络", 3),
    "CS204": ("人工智能导论", 2),
    "CS205": ("离散数学", 3),
    "MA101": ("高等数学A", 5),
    "EN101": ("大学英语", 2),
}

# 课程 -> (直接先修列表, 条款编号, 条款原文)
_CLAUSES = {
    "CS101": ("2024-CS-3.1.1", ["《程序设计基础》为专业基础课，无先修要求。"]),
    "CS201": ("2024-CS-3.2.1", ["学生须先修完成《程序设计基础》并取得学分，方可选修《数据结构》。"]),
    "CS202": ("2024-CS-3.3.1", ["选修《操作系统》须先修完成《数据结构》。"]),
    "CS203": ("2024-CS-3.4.1", ["选修《计算机网络》须先修完成《数据结构》。"]),
    "CS205": ("2024-CS-3.5.1", [
        "《离散数学》无先修要求，春季学期开设。",
        "《离散数学》须先修完成《高等数学A》，春季学期开设。",
    ]),
    "CS204": ("2024-CS-3.6.1", ["《人工智能导论》须先修完成《程序设计基础》，容量上限以开课计划为准。"]),
    "MA101": ("2024-GE-1.1", ["公共课按教务处统一安排。"]),
    "EN101": ("2024-GE-1.1", ["公共课按教务处统一安排。"]),
}

# 条款版本：条款编号 -> [(生效起, 生效止, 原文)]
_RULE_VERSIONS: dict[str, list[tuple[str, str | None, str]]] = {
    "2024-CS-3.1.1": [("2024-09-01", None, "《程序设计基础》为专业基础课，无先修要求。")],
    "2024-CS-3.2.1": [("2024-09-01", None, "学生须先修完成《程序设计基础》并取得学分，方可选修《数据结构》。")],
    "2024-CS-3.3.1": [("2024-09-01", None, "选修《操作系统》须先修完成《数据结构》。")],
    "2024-CS-3.4.1": [("2024-09-01", None, "选修《计算机网络》须先修完成《数据结构》。")],
    # 异常路径 C：两版生效日期重叠，系统必须两版并附、不得自行合并
    "2024-CS-3.5.1": [
        ("2024-09-01", None, "《离散数学》无先修要求，春季学期开设。"),
        ("2025-02-01", None, "《离散数学》须先修完成《高等数学A》，春季学期开设。"),
    ],
    "2024-CS-3.6.1": [("2024-09-01", None, "《人工智能导论》须先修完成《程序设计基础》，容量上限以开课计划为准。")],
    "2024-GE-1.1": [("2024-09-01", None, "公共课按教务处统一安排。")],
}

# 开课班：编号 -> (课程, 时段, 教室, 容量, 已选, 教师工号)
_OFFERINGS = {
    "DS-01": ("CS201", "3-5-6", "A101", 60, 45, "T001"),
    "DS-02": ("CS201", "2-3-4", "A102", 60, 52, "T001"),
    "PF-01": ("CS101", "2-3-4", "A103", 60, 55, "T002"),
    "PF-02": ("CS101", "1-1-2", "A103", 60, 50, "T002"),
    # 异常路径 A：C303 没有任何场地状态记录 -> 不出建议，转人工核对
    "PF-03": ("CS101", "5-3-4", "C303", 60, 20, "T002"),
    "OS-01": ("CS202", "3-5-6", "B201", 50, 40, "T003"),
    "OS-02": ("CS202", "2-5-6", "B203", 50, 38, "T003"),
    "CN-01": ("CS203", "3-5-6", "B202", 50, 47, "T004"),
    "AI-01": ("CS204", "4-3-4", "A101", 60, 60, "T005"),
    "DM-01": ("CS205", "4-1-2", "A102", 50, 30, "T006"),
}

_ROOMS = {"A101": 80, "A102": 80, "A103": 60, "B201": 60, "B202": 60, "B203": 60, "C303": 60}
# 有场地状态记录的教室 -> 状态（free / occupied / maintenance）
_ROOM_STATES = {"A101": "free", "A102": "free", "A103": "free", "B201": "free", "B202": "free", "B203": "free"}

# 学生：学号 -> (已修课程及是否通过, 当前已选, 班级)
_STUDENTS = {
    "20240101": ({"CS101": True, "MA101": True, "EN101": True}, [], "CS24-1"),
    "20240102": ({"MA101": True, "EN101": True, "CS101": False}, [], "CS24-1"),
    "20240103": ({"CS101": True, "CS201": True, "MA101": True}, ["DS-02"], "CS24-2"),
}

MAJOR = ("计算机科学与技术", "2024")


def build_nodes() -> list[dict]:
    nodes: list[dict] = [{"id": "major:CS2024", "type": "Major", "props": {"name": MAJOR[0], "grade": MAJOR[1]}}]
    for code, (name, credits) in _COURSES.items():
        nodes.append({"id": f"course:{code}", "type": "Course", "props": {"code": code, "name": name, "credits": credits}})
    for oid, (code, slot, room, cap, enrolled, teacher) in _OFFERINGS.items():
        nodes.append({
            "id": f"offering:{oid}", "type": "Offering",
            "props": {"course": f"course:{code}", "term": TERM, "capacity": cap, "enrolled": enrolled},
        })
    for room, cap in _ROOMS.items():
        nodes.append({"id": f"room:{room}", "type": "Room", "props": {"name": room, "capacity": cap}})
    for slot in {o[1] for o in _OFFERINGS.values()}:
        weekday, *periods = slot.split("-")
        nodes.append({"id": f"slot:{slot}", "type": "TimeSlot", "props": {"weekday": int(weekday), "periods": periods}})
    for room, state in _ROOM_STATES.items():
        nodes.append({"id": f"roomstate:{room}@{ON_DATE}", "type": "RoomState", "props": {"state": state, "on_date": ON_DATE}})
    # 多门课程可能共用同一条款（公共课），节点必须去重
    for clause_id in sorted({c[0] for c in _CLAUSES.values()}):
        nodes.append({"id": f"clause:{clause_id}", "type": "RuleClause", "props": {"clause_id": clause_id}})
    for t in sorted({o[5] for o in _OFFERINGS.values()}):
        # 教师只存工号；姓名不进图谱、不进模型上下文
        nodes.append({"id": f"teacher:{t}", "type": "Teacher", "props": {"teacher_id": t}})
    return nodes


def build_edges() -> list[dict]:
    edges: list[dict] = []
    # 先修关系：src = 目标课程，dst = 先修课程（与 4.3 递归 CTE 方向一致）
    for code, prereqs in {"CS201": ["CS101"], "CS202": ["CS201", "CS101"], "CS203": ["CS201"], "CS204": ["CS101"]}.items():
        for p in prereqs:
            edges.append({"src": f"course:{code}", "rel": "PREREQUISITE_OF", "dst": f"course:{p}"})
    for code in _COURSES:
        edges.append({"src": f"course:{code}", "rel": "BELONGS_TO", "dst": "major:CS2024"})
        clause_id = _CLAUSES[code][0]
        edges.append({"src": f"course:{code}", "rel": "GOVERNED_BY", "dst": f"clause:{clause_id}"})
    for oid, (code, slot, room, _cap, _enr, teacher) in _OFFERINGS.items():
        edges.append({"src": f"course:{code}", "rel": "OFFERED_AS", "dst": f"offering:{oid}"})
        edges.append({"src": f"offering:{oid}", "rel": "AT_SLOT", "dst": f"slot:{slot}"})
        edges.append({"src": f"offering:{oid}", "rel": "HELD_IN", "dst": f"room:{room}"})
        edges.append({"src": f"offering:{oid}", "rel": "TAUGHT_BY", "dst": f"teacher:{teacher}"})
    for room in _ROOM_STATES:
        edges.append({"src": f"roomstate:{room}@{ON_DATE}", "rel": "ROOM_STATE_OF", "dst": f"room:{room}"})
    return edges


def build_rule_versions() -> list[dict]:
    rows = []
    for clause_id, versions in _RULE_VERSIONS.items():
        for eff_from, eff_to, text in versions:
            rows.append({"clause_id": clause_id, "effective_from": eff_from, "effective_to": eff_to, "text": text})
    return rows


def build_students(salt: str) -> tuple[list[dict], list[dict], list[dict]]:
    records, enrollments, profiles = [], [], []
    for sid, (passed, enrolled, class_id) in _STUDENTS.items():
        ref = student_ref(salt, sid)
        for code, ok in passed.items():
            credits = _COURSES[code][1] if ok else 0
            records.append({"student_ref": ref, "course_id": f"course:{code}", "passed": ok, "credits": credits})
        for oid in enrolled:
            enrollments.append({"student_ref": ref, "offering_id": f"offering:{oid}"})
        profiles.append({"student_ref": ref, "major": MAJOR[0], "grade": MAJOR[1], "class_id": class_id})
    return records, enrollments, profiles


def load_seed(store: KgStore, salt: str, fetched_at: str | None = None) -> None:
    store.replace_snapshot(build_nodes(), build_edges(), VERSION, fetched_at)
    store.replace_rule_versions(build_rule_versions(), VERSION)
    records, enrollments, profiles = build_students(salt)
    store.replace_students(records, enrollments, profiles, VERSION)


__all__ = ["load_seed", "TERM", "ON_DATE", "VERSION", "utcnow_iso"]
