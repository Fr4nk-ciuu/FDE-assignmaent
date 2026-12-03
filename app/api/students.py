"""学生列表（嵌入组件下拉用）：只返回当前会话可见范围内的 student_ref，不含姓名学号。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import authenticate, respond, services
from app.common.envelope import ok
from app.config import Session
from app.guard import rbac
from app.guard.rbac import Role

router = APIRouter()

# 显示名 = 班级 · 哈希前 6 位；真实环境的姓名由教务系统前端按权限自行渲染，本系统不持有姓名


@router.get("/students")
def students(request: Request, ctx: Session = Depends(authenticate)):
    svc = services(request)
    rbac.assert_role(svc["store"], ctx, "students", "read")
    with svc["store"].conn() as c:
        rows = c.execute("SELECT student_ref, class_id FROM student_profile ORDER BY student_ref").fetchall()
    role = Role(ctx.role)
    out = []
    for r in rows:
        if role is Role.STUDENT and r["student_ref"] != ctx.own_student_ref:
            continue
        if role is Role.COUNSELOR and r["class_id"] not in ctx.class_ids:
            continue
        out.append({"student_ref": r["student_ref"], "class_id": r["class_id"], "label": f"{r['class_id']}·{r['student_ref'][:6]}"})
    return respond(ok(out))
