"""预检用例编排（技术方案 3.4 一次预检的运行时序）。

只读：不替学生选课、不改成绩、不改培养计划。需要人工处理时只建交接单，不执行任何变更。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.adapters.kg_store import KgStore
from app.adapters.ollama_client import OllamaClient, extract_json
from app.common.errors import InvalidInput, ModelUnavailable
from app.config import Session
from app.domain.graph.query import GraphQuery
from app.domain.rules import MANUAL_REASONS, Conflict, evaluate
from app.guard.rbac import ROLE_CODE, Role, pre_screen
from app.prompts import load_prompt
from app.service import explain as ex
from app.service.handoff import create_handoff

# 四类转人工情形的默认接手人（技术方案 5.2 "谁能处理"）
DEFAULT_OWNERS = {
    "ROOM_STATE_MISSING": "唐映秋（排课专员，向场地管理方核实）",
    "ROOM_STATE_ABNORMAL": "唐映秋（排课专员，向场地管理方核实）",
    "RULE_VERSION_CONFLICT": "傅景（质量专员，裁定不可代签）",
    "NO_CLAUSE": "叶书（专业负责人，确认条款）",
}


@dataclass
class PrecheckInput:
    student_ref: str
    term: str
    offering_ids: list[str]
    query_text: str | None = None


@dataclass
class PrecheckResult:
    data: dict[str, Any]
    http_status: int = 200
    conflicts: list[Conflict] = field(default_factory=list)


def parse_intent(llm: OllamaClient | None, graph: GraphQuery, user_text: str, term: str) -> dict[str, Any] | None:
    """P1 意图解析。失败返回 None，由前端给筛选器，不猜。"""
    if llm is None or not user_text:
        return None
    options = [{"code": o["course_code"], "name": o["course_name"]} for o in
               (graph.offering(i) for i in graph.offering_ids()) if o and o["term"] == term]
    user = (
        "<<<TASK>>>把学生的一句话解析为选课查询条件。<<<END_TASK>>>\n\n"
        f"<<<COURSES>>>{options}<<<END_COURSES>>>\n\n"
        f"<<<QUERY>>>{user_text[:200]}<<<END_QUERY>>>"
    )
    try:
        import json

        return extract_json(llm.chat(load_prompt("p1_nl2query"), user, json_mode=True))
    except ModelUnavailable:
        return None


def find_alternatives(graph: GraphQuery, conflicts: list[Conflict], requested: list[dict], current: list[dict]) -> list[dict]:
    """≤2 条可执行替代：只挑同课程其他班中无时段冲突、未满、场地空闲的开课班。"""
    out: list[dict] = []
    seen: set[str] = set()
    requested_ids = {o["id"] for o in requested}

    def clashes(cand: dict, exclude: str) -> bool:
        from app.domain.rules.timetable import _clash

        return any(_clash(cand, o) for o in requested if o["id"] != exclude) or any(_clash(cand, o) for o in current)

    for c in conflicts:
        if c.code not in ("TIMESLOT_CLASH", "PREREQ_NOT_MET", "CAPACITY_FULL"):
            continue
        courses = c.extra.get("missing", []) if c.code == "PREREQ_NOT_MET" else [graph.offering(c.offering)["course_id"]]
        for course_id in courses:
            for cand in graph.offerings_of_course(course_id):
                if cand["id"] in requested_ids or cand["id"] in seen:
                    continue
                if cand["enrolled"] >= cand["capacity"]:
                    continue
                if graph.room_state(cand["room_id"]) != "free":
                    continue  # 场地状态不明的班不作为替代推荐
                if clashes(cand, c.offering):
                    continue
                seen.add(cand["id"])
                out.append({"offering": cand["id"], "for": c.code, "course": cand["course_id"]})
    return out[:2]


def run_precheck(
    store: KgStore,
    graph: GraphQuery,
    llm: OllamaClient | None,
    ctx: Session,
    body: PrecheckInput,
    on_date: str,
) -> PrecheckResult:
    # 0. P5 兜底：恶意/越界请求直接固定回复语，不进判定
    blocked, category, reply = pre_screen(body.query_text)
    if blocked:
        store.record_event("precheck", {"blocked": category})
        return PrecheckResult({"blocked": True, "category": category, "reply": reply, "degraded": False})

    # 1. 校验开课班存在
    offerings = [graph.offering(o) for o in body.offering_ids]
    if not offerings or any(o is None for o in offerings):
        raise InvalidInput("开课班不存在或格式错误，应形如 offering:DS-01")
    requested_ids = {o["id"] for o in offerings}

    # 2. 快照时间戳：超期标 degraded，仍给结论（DATA_STALE）
    snap = graph.snapshot_state()
    data_version = snap["data_version"]
    if data_version is None:
        raise InvalidInput("知识图谱快照为空，请先运行 scripts/seed_kg.py 装载快照")

    # 3. 规则判定（唯一有权给结论的地方）
    conflicts = evaluate(graph, body.offering_ids, body.student_ref, on_date)
    current = [o for o in (graph.offering(e) for e in graph.enrollments(body.student_ref)) if o]
    alternatives = find_alternatives(graph, conflicts, offerings, current)

    # 4. 解释：模型只做人话，grounding 不过即模板
    profile = graph.student_profile(body.student_ref)
    passed = graph.passed_courses(body.student_ref)
    if conflicts:
        facts = ex.build_facts(graph, body.term, profile, conflicts, passed)
        alt_facts = ex.build_alternatives(graph, alternatives)
        text, source = ex.build_explanation(llm, facts, alt_facts, graph.all_course_names())
    else:
        facts, alt_facts = {"pending_fields": [], "conflicts": []}, []
        text, source = ex.render_clean(profile, body.term), "template"

    # 5. 转人工：由代码分支决定，不由模型判断
    manual_codes = [c.code for c in conflicts if c.manual]
    pending = sorted({p for c in conflicts for p in c.pending} | {MANUAL_REASONS[c] for c in manual_codes})
    need_confirm = bool(manual_codes)

    # 6. 留痕：M1 分子 = 被拦截并给出可执行替代的笔数；M5 分子 = 场地类转人工笔数
    store.record_event("precheck", {"term": body.term, "n": len(offerings)})
    if conflicts and alternatives:
        store.record_event("intercept", {"alternatives": [a["offering"] for a in alternatives]})
    if any(c.code.startswith("ROOM_STATE") for c in conflicts):
        store.record_event("manual_room", {})

    # 7. 交接单：五要素缺一不得转交。学生无建单权，只返回草案；辅导员/排课专员直接建单
    handoff: dict[str, Any] | None = None
    status = 200
    if need_confirm:
        owner = DEFAULT_OWNERS[manual_codes[0]]
        draft = {
            "term": body.term,
            "student_ref": body.student_ref,
            "offering_ids": body.offering_ids,
            "open_items": "；".join(pending),
            "owner": owner,
        }
        if Role(ctx.role) in (Role.COUNSELOR, Role.SCHEDULER):
            handoff = create_handoff(store, graph, ctx, draft, suggestion=[a["offering"] for a in alternatives],
                                     facts_cited=[b for c in conflicts for b in c.basis])
            status = 409  # NEED_CONFIRM：须人工确认，已建交接单
        else:
            handoff = {"draft": True, **draft, "biz_no": "待取号", "status": "未建单"}

    data = {
        "term": body.term,
        "student_ref": body.student_ref[:8] + "…",
        "offering_ids": body.offering_ids,
        "data_version": data_version,
        "snapshot": snap,
        "degraded": source == "template",
        "explanation_source": source,
        "explanation": text,
        "conflicts": [c.to_dict() for c in conflicts],
        "alternatives": ex.build_alternatives(graph, alternatives),
        "pending_fields": pending,
        "need_confirm": need_confirm,
        "handoff": handoff,
        "note": "本结果仅供参考，以教务系统最终结果为准",
    }
    if body.query_text:
        data["intent"] = parse_intent(llm, graph, body.query_text, body.term)
    return PrecheckResult(data, status, conflicts)
