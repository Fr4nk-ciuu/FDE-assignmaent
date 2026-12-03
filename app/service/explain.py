"""解释层（技术方案 3.6 降级矩阵 / 提示词设计 P2 + P4）。

模型只做"把结构化结论转成人话"，判定不在这里。
闸门顺序：代码侧确定性 grounding 校验 -> 模型 P4 逐句校验 -> 任一不过整段丢弃、改用模板。
"""

from __future__ import annotations

import re
from typing import Any

from app.adapters.ollama_client import OllamaClient, extract_json
from app.common.errors import ModelUnavailable
from app.domain.graph.query import GraphQuery
from app.domain.rules.conflict import MANUAL_REASONS, Conflict
from app.prompts import load_prompt

# 承诺性 / 推测性表述：出现即判 FALSE（提示词 P2 规则 3、4）
FORBIDDEN_PHRASES = ("已帮你", "已经帮你", "帮你放开", "帮你处理", "我会处理", "我会帮你", "保证能选上", "我认为", "可能", "大概")

_OFFERING_RE = re.compile(r"\b[A-Z]{2,3}-\d{2}\b")
_CLAUSE_RE = re.compile(r"\b\d{4}-[A-Z]{2,3}-\d(?:\.\d)+\b")
_COURSE_RE = re.compile(r"\b[A-Z]{2}\d{3}\b")
_ROOM_RE = re.compile(r"(?<![A-Za-z])[A-C]\d{3}(?!\d)")

WEEKDAYS = "一二三四五六日"


def _slot_parts(slot: str | None) -> tuple[int | None, str | None]:
    if not slot:
        return None, None
    wd, *ps = slot.split("-")
    return int(wd), "-".join(ps)


def fmt_slot(slot: str | None) -> str:
    wd, ps = _slot_parts(slot)
    return f"周{WEEKDAYS[wd - 1]}{ps}节" if wd else ""


# ---------- 事实块（无 PII） ----------
def build_facts(
    graph: GraphQuery,
    term: str,
    profile: dict[str, Any] | None,
    conflicts: list[Conflict],
    passed: dict[str, bool],
) -> dict[str, Any]:
    """按提示词 P2 用户消息模板拼事实：只放课程号/课程名、时段、教室、条款，不放姓名学号成绩。"""
    items: list[dict[str, Any]] = []
    for c in conflicts:
        o = graph.offering(c.offering)
        item: dict[str, Any] = {"type": c.type, "code": c.code, "course": o["course_name"] if o else c.offering}
        if c.code == "PREREQ_NOT_MET":
            item["missing"] = [graph.course_name(m) for m in c.extra.get("missing", [])]
            item["missing_status"] = c.extra.get("missing_status", [])
            item["clause"] = graph.clause_ids_of(o["course_id"]) if o else []
        elif c.code == "TIMESLOT_CLASH":
            other = graph.offering(f"offering:{c.extra.get('clash_with')}")
            item["clash_with"] = other["course_name"] if other else c.extra.get("clash_with")
            wd, ps = _slot_parts(c.extra.get("slot"))
            item["weekday"], item["slots"] = wd, ps
        elif c.code == "CAPACITY_FULL":
            item["capacity"], item["enrolled"] = o["capacity"], o["enrolled"]
        elif c.code in ("ROOM_STATE_MISSING", "ROOM_STATE_ABNORMAL"):
            item["room"] = o["room_name"] if o else None
        elif c.code == "RULE_VERSION_CONFLICT":
            item["clause"] = c.extra.get("clause_id")
            item["versions"] = c.extra.get("versions", [])
        items.append(item)
    return {
        "term": term,
        "student_major": (profile or {}).get("major"),
        "student_grade": (profile or {}).get("grade"),
        "conflicts": items,
        "passed_courses": [graph.course_name(k) for k, ok in passed.items() if ok],
        "pending_fields": sorted({p for c in conflicts for p in c.pending}),
    }


def build_alternatives(graph: GraphQuery, alts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for a in alts:
        o = graph.offering(a["offering"])
        wd, ps = _slot_parts(o["slot"])
        out.append({"course": o["course_name"], "offering": o["code"], "weekday": wd, "slots": ps})
    return out


# ---------- 模板话术（降级模式，结论仍然正确） ----------
def render_template(facts: dict[str, Any], alternatives: list[dict[str, Any]] | None = None) -> str:
    reasons, bases = [], []
    for c in facts["conflicts"]:
        t = c["type"]
        if t == "prerequisite":
            reasons.append(f"{c['course']}要求先修{'、'.join(c['missing'])}，你的已修课程中没有通过该课")
            if c.get("clause"):
                bases.append("培养方案条款" + "、".join(c["clause"]))
            bases.append("已修课程记录：" + "、".join(f"{m}—{s}" for m, s in zip(c["missing"], c.get("missing_status", []))))
        elif t == "timeslot":
            reasons.append(f"{c['course']}与{c['clash_with']}同在周{WEEKDAYS[c['weekday'] - 1]}{c['slots']}节")
            bases.append(f"时段记录：{c['course']}与{c['clash_with']}同为周{WEEKDAYS[c['weekday'] - 1]}{c['slots']}节")
        elif t == "capacity":
            reasons.append(f"{c['course']}班已满（{c['enrolled']}/{c['capacity']}）")
            bases.append(f"容量记录：capacity={c['capacity']}，enrolled={c['enrolled']}")
        elif t == "room_state":
            reasons.append(f"{c['course']}所在{c.get('room')}场地状态缺失或异常，无法判定，暂不出建议，请人工核对场地占用")
            bases.append(f"场地记录：room={c.get('room')}，状态=无记录或非空闲")
        elif t == "rule_version":
            reasons.append(f"{c['course']}适用条款{c['clause']}存在{len(c.get('versions', []))}版并存，两版并附上报，不自行合并")
            bases.extend(f"条款{c['clause']} 自{v['effective_from']}起：{v['text']}" for v in c.get("versions", []))
    if not reasons:
        reasons.append("本次拟选未发现冲突")
    # 建议：四类转人工情形不出建议，只说清该谁处理；其余有替代列替代，没有就写死这句话（黄金样例 5）
    manual_reasons = [MANUAL_REASONS[c["code"]] for c in facts["conflicts"] if c.get("code") in MANUAL_REASONS]
    if manual_reasons:
        sugg = "；".join(dict.fromkeys(manual_reasons))
    elif alternatives:
        sugg = "；".join(f"可改选{a['course']}{a['offering']}班（周{WEEKDAYS[a['weekday'] - 1]}{a['slots']}节）" for a in alternatives)
    else:
        sugg = "暂无自动替代，请联系辅导员"
    if facts.get("pending_fields"):
        sugg += "。待确认：" + "、".join(facts["pending_fields"])
    bases = [b.rstrip("。") for b in bases if b]
    return f"原因：{'；'.join(reasons)}。\n依据：{'；'.join(bases)}。\n建议：{sugg}。"


def render_clean(profile: dict | None, term: str) -> str:
    """无冲突时的固定话术。"""
    return (
        f"原因：{term} 学期本次拟选课程未发现先修、时段、容量或场地冲突。\n"
        f"依据：培养方案条款与已修课程、课表记录已逐条核对。\n"
        "建议：可以提交，最终结果以教务系统最终结果为准。"
    )


# ---------- grounding 校验（代码侧确定性规则 + 模型 P4） ----------
def verify_grounding(
    text: str,
    facts: dict[str, Any],
    alternatives: list[dict[str, Any]] | None = None,
    universe_names: set[str] | None = None,
) -> tuple[bool, list[str]]:
    """确定性校验：返回 (是否通过, 不通过原因)。不依赖模型，Ollama 不在也能工作。"""
    reasons: list[str] = []
    for p in FORBIDDEN_PHRASES:
        if p in text:
            reasons.append(f"含禁止表述「{p}」")
    allowed_offerings = {a["offering"] for a in (alternatives or [])}
    allowed_clauses: set[str] = set()
    for c in facts["conflicts"]:
        v = c.get("clause")
        allowed_clauses.update(v if isinstance(v, list) else ([v] if v else []))
    allowed_courses = {c["course"] for c in facts["conflicts"]} | {a["course"] for a in (alternatives or [])}
    # 事实里出现过的全部字符串（missing / clash_with / versions 等嵌套字段都算"已给出"）
    leaves = set(_strings(facts["conflicts"])) | set(facts.get("passed_courses", []))
    allowed_codes = {s for s in leaves if _COURSE_RE.fullmatch(s)}
    for m in set(_OFFERING_RE.findall(text)):
        if m not in allowed_offerings:
            reasons.append(f"提到不存在的开课班 {m}")
    for m in set(_CLAUSE_RE.findall(text)):
        if m not in allowed_clauses:
            reasons.append(f"提到未给出的条款 {m}")
    for m in set(_COURSE_RE.findall(text)):
        if m not in allowed_codes:
            reasons.append(f"提到事实里没有的课程号 {m}")
    # 课程名：文本里出现了"全库有、事实里没有"的课程名 -> 黄金样例 6
    allowed_names = allowed_courses | leaves
    for name in universe_names or ():
        if name in text and name not in allowed_names:
            reasons.append(f"提到事实里没有的课程「{name}」")
    # 硬要求：有待确认字段时必须写出来
    if facts.get("pending_fields") and "待确认" not in text:
        reasons.append("未标明待确认字段")
    return (not reasons), reasons


def _strings(obj: Any) -> list[str]:
    """递归收集事实块里的所有字符串叶子。"""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, (list, tuple)):
        return [s for v in obj for s in _strings(v)]
    return []


def _verify_with_model(llm: OllamaClient | None, facts: dict, alternatives: list[dict], text: str) -> list[str]:
    """P4：逐句核对。解析失败或任一句非 TRUE 即整段不通过。"""
    if llm is None:
        return []
    user = (
        "<<<TASK>>>校验解释文本的每个断言。<<<END_TASK>>>\n\n"
        f"<<<FACTS>>>{_dump(facts)}<<<END_FACTS>>>\n\n<<<TEXT>>>{text}<<<END_TEXT>>>"
    )
    verdicts = extract_json(llm.chat(load_prompt("p4_verify"), user, json_mode=True))
    if not isinstance(verdicts, list) or not verdicts:
        return ["P4 输出无法解析"]
    bad = [v.get("sentence", "") for v in verdicts if not isinstance(v, dict) or v.get("verdict") != "TRUE"]
    return [f"P4 判 FALSE：{s}" for s in bad]


def build_explanation(
    llm: OllamaClient | None,
    facts: dict[str, Any],
    alternatives: list[dict[str, Any]] | None = None,
    universe_names: set[str] | None = None,
) -> tuple[str, str]:
    """返回 (解释文本, 来源)。来源只有两种：model / template。

    模型不可用、超时、输出不合法、任一 grounding 校验不过 -> 整段丢弃，改用模板。
    """
    template = render_template(facts, alternatives)
    if llm is None:
        return template, "template"
    try:
        user = (
            "<<<TASK>>>解释本次选课的冲突并给出替代建议。<<<END_TASK>>>\n\n"
            f"<<<FACTS>>>\n{_dump(facts)}\n<<<END_FACTS>>>\n\n"
            f"<<<ALTERNATIVES>>>\n{_dump(alternatives or [])}\n<<<END_ALTERNATIVES>>>\n\n"
            "<<<QUERY>>><<<END_QUERY>>>"
        )
        text = llm.chat(load_prompt("p2_explain"), user).strip()
    except ModelUnavailable:
        return template, "template"
    ok, reasons = verify_grounding(text, facts, alternatives, universe_names)
    if ok:
        try:
            reasons = _verify_with_model(llm, facts, alternatives or [], text)
        except ModelUnavailable as exc:
            reasons = [f"P4 不可用：{exc.msg}"]  # 校验器本身失败 = 判不通过，宁可再生硬
        ok = not reasons
    if not ok:
        return template, "template"
    return text, "model"


def _dump(obj: Any) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False, indent=1)
