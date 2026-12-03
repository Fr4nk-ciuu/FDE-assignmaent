"""预检接口：冲突明细 + ≤2 条替代 + 依据原记录字段（核心用例 O2）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import authenticate, respond, services
from app.common.envelope import ok
from app.config import Session
from app.guard import rbac, scope
from app.service.precheck import PrecheckInput, run_precheck

router = APIRouter()


class PrecheckRequest(BaseModel):
    # extra="ignore"：请求体里偷带 role / class_id 等字段一律丢弃
    model_config = ConfigDict(extra="ignore")

    student_ref: str = Field(min_length=64, max_length=64, description="学生学号的盐化哈希")
    term: str = Field(min_length=1, max_length=20)
    offering_ids: list[str] = Field(min_length=1, max_length=10, description="形如 offering:DS-01")
    query_text: str | None = Field(default=None, max_length=200)


@router.post("/precheck")
def precheck(request: Request, body: PrecheckRequest, ctx: Session = Depends(authenticate)):
    svc = services(request)
    store = svc["store"]
    rbac.assert_role(store, ctx, "precheck", "read")
    scope.assert_scope(store, ctx, body.student_ref)
    result = run_precheck(
        store, svc["graph"], svc["llm"], ctx,
        PrecheckInput(body.student_ref, body.term, body.offering_ids, body.query_text),
        svc["settings"].kg.on_date,
    )
    return respond(ok(result.data), result.http_status)
