"""交接单接口：发起 / 查看 / 流转（五要素，缺一不得转交）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import authenticate, respond, services
from app.common.envelope import ok
from app.common.errors import InvalidInput
from app.config import Session
from app.guard import rbac, scope
from app.service.handoff import create_handoff, summarize, update_handoff

router = APIRouter()


class HandoffRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    student_ref: str = Field(min_length=64, max_length=64)
    term: str = Field(min_length=1, max_length=20)
    offering_ids: list[str] = Field(min_length=1, max_length=10)
    open_items: str = Field(max_length=500, description="未解决事项，禁止留空")
    owner: str = Field(max_length=50, description="接手人，必须有人接手")
    suggestion: list[str] = Field(default_factory=list)
    facts_cited: list[str] = Field(default_factory=list)


class HandoffPatch(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str | None = None
    reject_reason_code: str | None = None
    signed_by: str | None = None
    owner: str | None = None


@router.post("/handoff", status_code=201)
def create(request: Request, body: HandoffRequest, ctx: Session = Depends(authenticate)):
    svc = services(request)
    rbac.assert_role(svc["store"], ctx, "handoff", "create")
    scope.assert_scope(svc["store"], ctx, body.student_ref)
    h = create_handoff(svc["store"], svc["graph"], ctx, body.model_dump(), body.suggestion, body.facts_cited)
    return respond(ok(h), 201)


@router.get("/handoff/{biz_no}")
def get_one(request: Request, biz_no: str, ctx: Session = Depends(authenticate)):
    svc = services(request)
    rbac.assert_role(svc["store"], ctx, "handoff", "read")
    h = svc["store"].get_handoff(biz_no)
    if not h:
        raise InvalidInput("交接单不存在")
    # 角色通过不等于数据范围通过：辅导员仍只能读取本班学生的交接单。
    scope.assert_scope(svc["store"], ctx, h["student_ref"])
    return respond(ok(summarize(h)))


@router.patch("/handoff/{biz_no}")
def patch(request: Request, biz_no: str, body: HandoffPatch, ctx: Session = Depends(authenticate)):
    svc = services(request)
    # 二次校验：写交接单前重查一次权限与数据范围（防 TOCTOU）
    rbac.assert_role(svc["store"], ctx, "handoff", "update")
    existing = svc["store"].get_handoff(biz_no)
    if not existing:
        raise InvalidInput("交接单不存在")
    scope.assert_scope(svc["store"], ctx, existing["student_ref"])
    h = update_handoff(svc["store"], ctx, biz_no, body.model_dump(exclude_none=True))
    return respond(ok(h))
