"""图谱只读查询接口：先修闭包（教务复核用）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import authenticate, respond, services
from app.common.envelope import ok
from app.common.errors import InvalidInput
from app.config import Session
from app.guard import rbac

router = APIRouter()


@router.get("/graph/prereq-closure")
def prereq_closure(request: Request, course_id: str = Query(min_length=1), ctx: Session = Depends(authenticate)):
    svc = services(request)
    rbac.assert_role(svc["store"], ctx, "graph", "read")
    graph = svc["graph"]
    if not course_id.startswith("course:"):
        course_id = "course:" + course_id
    if not graph.course(course_id):
        raise InvalidInput("课程不存在")
    closure = graph.store.prereq_closure(course_id)
    return respond(ok({
        "course_id": course_id,
        "course_name": graph.course_name(course_id),
        "closure": [{"course_id": c, "name": graph.course_name(c)} for c in closure],
        "data_version": graph.data_version(),
    }))
