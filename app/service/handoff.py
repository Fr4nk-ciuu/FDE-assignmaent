"""交接单：五要素必填，缺一不得转交（技术方案 5.3，对齐 O3）。

交接单只代表"需要人工在各自系统执行"，本身不执行任何变更。
"""

from __future__ import annotations

from typing import Any

from app.adapters.kg_store import KgStore, utcnow_iso
from app.common.errors import ForbiddenScope, InvalidInput
from app.config import Session
from app.domain.graph.query import GraphQuery
from app.guard.rbac import ROLE_CODE, Role

STATUS_FLOW = {
    "待核实": {"处理中"},
    "处理中": {"待签核", "退回"},
    "待签核": {"已闭环", "退回"},
    "退回": {"处理中"},
    "已闭环": set(),
}
REJECT_CODES = ("资料不全", "条款不明", "场地待核", "规则两版", "重复提交")


def _check_five(biz_no: str, doc_version: str, status: str, open_items: str, owner: str) -> None:
    """五要素：业务编号 / 当前版本 / 处理状态 / 未解决事项 / 接手人。"""
    missing = [n for n, v in (("业务编号", biz_no), ("当前版本", doc_version), ("处理状态", status),
                               ("未解决事项", open_items), ("接手人", owner)) if not (v and str(v).strip())]
    if missing:
        raise InvalidInput("交接单五要素缺一不可，缺少：" + "、".join(missing))


def create_handoff(
    store: KgStore,
    graph: GraphQuery,
    ctx: Session,
    draft: dict[str, Any],
    suggestion: list[str] | None = None,
    facts_cited: list[str] | None = None,
) -> dict[str, Any]:
    if not (draft.get("open_items") or "").strip():
        raise InvalidInput("未解决事项禁止留空")
    if not (draft.get("owner") or "").strip():
        raise InvalidInput("必须有接手人，发消息不算完成")
    student_ref = draft.get("student_ref", "")
    if not graph.student_profile(student_ref):
        raise InvalidInput("学生不存在或不在当前快照中")
    offering_ids = draft.get("offering_ids", [])
    offerings = [graph.offering(oid) for oid in offering_ids]
    if not offerings or any(o is None for o in offerings):
        raise InvalidInput("交接单包含不存在的开课班")
    if any(o["term"] != draft.get("term") for o in offerings):
        raise InvalidInput("交接单学期与开课班学期不一致")
    doc_version = graph.data_version()
    if not doc_version:
        # 必须先校验再取号，避免返回 400 时数据库里已残留一张不完整交接单。
        raise InvalidInput("知识图谱版本缺失，不能创建交接单")
    role = Role(ctx.role)
    if role not in ROLE_CODE:
        raise InvalidInput("当前角色无建单权")
    biz_no = store.create_handoff({
        "term": draft["term"],
        "role_code": ROLE_CODE[role],
        "doc_version": doc_version,
        "status": "待核实",
        "open_items": draft["open_items"],
        "owner": draft["owner"],
        "student_ref": draft["student_ref"],
        "offering_ids": draft.get("offering_ids", []),
        "suggestion": suggestion or [],
        "facts_cited": facts_cited or [],
    })
    h = store.get_handoff(biz_no)
    _check_five(h["biz_no"], h["doc_version"], h["status"], h["open_items"], h["owner"])
    store.record_event("handoff", {"biz_no": biz_no})
    return summarize(h)


def update_handoff(store: KgStore, ctx: Session, biz_no: str, fields: dict[str, Any]) -> dict[str, Any]:
    h = store.get_handoff(biz_no)
    if not h:
        raise InvalidInput("交接单不存在")
    new_status = fields.get("status", h["status"])
    if new_status != h["status"] and new_status not in STATUS_FLOW.get(h["status"], set()):
        raise InvalidInput(f"状态不能从「{h['status']}」直接变为「{new_status}」")
    # 退回原因码必填，否则 M3 返工率不可计算
    reject_code = fields.get("reject_reason_code") or h.get("reject_reason_code")
    if new_status == "退回" and not reject_code:
        raise InvalidInput("退回原因码必填，供 M3 计算")
    if fields.get("reject_reason_code") and fields["reject_reason_code"] not in REJECT_CODES:
        raise InvalidInput("退回原因码须为：" + "、".join(REJECT_CODES))
    # 终审签核只有教务主任能做；排课专员 / 质量专员不能代签或自行闭环。
    role = Role(ctx.role)
    if fields.get("signed_by"):
        if role is not Role.DIRECTOR:
            raise ForbiddenScope("只有教务主任可以终审签核")
        if fields["signed_by"] != ctx.name:
            raise InvalidInput("签核人必须取当前服务端会话身份")
        if new_status != "已闭环":
            raise InvalidInput("签核只能随终审闭环完成")
    if new_status == "已闭环":
        if role is not Role.DIRECTOR:
            raise ForbiddenScope("只有教务主任可以终审闭环")
        # 签核人与确认时间均由服务端生成，不能由请求体伪造或省略。
        fields = dict(fields)
        fields["signed_by"] = ctx.name
        fields["confirmed_at"] = utcnow_iso()
    h = store.update_handoff(biz_no, fields)
    _check_five(h["biz_no"], h["doc_version"], h["status"], h["open_items"], h["owner"])
    return summarize(h)


def summarize(h: dict[str, Any]) -> dict[str, Any]:
    """结构化摘要；末尾一行是五要素编号，便于交接核对。"""
    h = dict(h)
    h["summary"] = f"{h['biz_no']}｜{h['doc_version']}｜{h['status']}｜{h['open_items']}｜{h['owner']}"
    return h
