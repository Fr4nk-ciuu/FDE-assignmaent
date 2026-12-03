"""指标取数：M1 冲突前置发现率、M5 场地类转人工笔数（试点期先能算出来）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import authenticate, respond, services
from app.common.envelope import ok
from app.config import Session
from app.guard import rbac

router = APIRouter()


@router.get("/metrics")
def metrics(request: Request, ctx: Session = Depends(authenticate)):
    svc = services(request)
    rbac.assert_role(svc["store"], ctx, "metrics", "read")
    c = svc["store"].event_counts()
    return respond(ok({
        "m1": {
            "name": "冲突前置发现率",
            "intercepted_with_alternative": c.get("intercept", 0),
            "note": "分母须由顾明岚与傅景双签口径后才能计算比率（技术方案 Q1）",
        },
        "m5": {
            "name": "错误建议率（场地类）",
            "manual_room_checks": c.get("manual_room", 0),
        },
        "handoffs_created": c.get("handoff", 0),
        "prechecks_total": c.get("precheck", 0),
    }))
