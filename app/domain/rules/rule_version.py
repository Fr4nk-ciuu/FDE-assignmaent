"""规则版本冲突检测（异常路径 C）：同一条款在判定日有多版生效即两版并附，不合并、不选宽松条款。"""

from __future__ import annotations

from app.domain.graph.query import GraphQuery

from .conflict import Conflict


def check_rule_versions(graph: GraphQuery, offering: dict, on_date: str) -> list[Conflict]:
    clause_ids = graph.clause_ids_of(offering["course_id"])
    if not clause_ids:
        # 资料缺依据：条款缺失 -> 不出建议（转人工情形 2）
        return [Conflict(
            type="rule_version",
            code="NO_CLAUSE",
            offering=offering["id"],
            msg=f"{offering['course_name']}没有关联的培养方案条款，依据不足，不出建议",
            basis=["条款记录：（无）"],
            pending=["培养方案条款须专业负责人确认"],
            manual=True,
        )]
    out: list[Conflict] = []
    for clause_id in clause_ids:
        versions = graph.store.rule_versions_on(clause_id, on_date)
        if not versions:
            out.append(Conflict(
                type="rule_version",
                code="NO_CLAUSE",
                offering=offering["id"],
                msg=f"{offering['course_name']}适用条款{clause_id}在{on_date}无生效版本，依据不足，不出建议",
                basis=[f"条款{clause_id}在判定日无生效版本"],
                pending=["条款生效版本须专业负责人确认"],
                manual=True,
                extra={"clause_id": clause_id, "versions": []},
            ))
            continue
        if len(versions) == 1:
            continue
        out.append(Conflict(
            type="rule_version",
            code="RULE_VERSION_CONFLICT",
            offering=offering["id"],
            msg=f"{offering['course_name']}适用的条款{clause_id}存在{len(versions)}版并存，两版并附上报，不自行合并",
            basis=[f"条款{clause_id} v{v['effective_from']}起：{v['text']}" for v in versions],
            pending=["两版规则须质量专员裁定（不可代签）"],
            manual=True,
            extra={"clause_id": clause_id, "versions": versions},
        ))
    return out
