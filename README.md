# 排课选课冲突前置校验系统 · MVP

> 项目：知行职业学院 · 排课选课与教务协作（FDE 九阶段训练案例）
> **选题相关代码在本仓库根目录**：`app/`（接口、规则引擎、图谱存储）、`scripts/`、`tests/`；课程各阶段材料在 `docs/`。
> 施工图：[`docs/技术方案.md`](docs/技术方案.md) · [`docs/提示词.md`](docs/提示词.md)
> 定位：**只读核对**。不替学生选课、不改成绩、不改培养计划；需要人工处理时只建交接单，不执行任何变更。

把冲突校验从"选课提交之后"前置到"提交之前"：输入学生与拟选开课班 → 规则引擎判定 → 本地模型解释 → grounding 校验 → 交接单。

## 快速开始

```bash
python -m venv .venv && .venv\Scripts\activate          # Windows（macOS/Linux: source .venv/bin/activate）
pip install -r requirements.txt

# Windows PowerShell: $env:STUDENT_SALT="任意本地盐"   bash: export STUDENT_SALT=任意本地盐
python -m scripts.seed_kg                                # 装载一个专业的知识图谱快照到 data/kg.db
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 http://127.0.0.1:8000 ，选身份 → 选学生 → 勾开课班 → 提交预检。`/docs` 是自动生成的接口文档。

**没有 Ollama 也能跑**：模型不可用时预检自动降级为规则模板，结论完全不变（`degraded=true`）。
要接真实模型：本机安装 Ollama 并 `ollama pull qwen2.5:7b-instruct`，启动时自动探活，无需改代码。

## 最小闭环（一次预检）

```
POST /api/v1/precheck           {student_ref, term, offering_ids[]}
  ├─ guard      角色-资源矩阵 + 数据范围（本人 / 本班 / 本专业），拒绝即 403 并写审计
  ├─ rules      规则版本 → 场地 → 先修闭包 → 容量 → 时段   ← 唯一有权给结论的地方
  ├─ explain    P2 生成解释 → 代码侧 grounding → P4 逐句校验 → 任一不过整段丢弃改模板
  └─ handoff    四类转人工情形：辅导员 / 排课专员直接建单（409），学生返回草案
```

演示身份（`config.yaml` 预置会话，只用于试点）：

| token | 角色 | 用途 |
|---|---|---|
| `dev-student-a/b/c` | 学生 | 本人预检；越权查他人 → 403 |
| `dev-counselor` | 辅导员 | 本班（CS24-1）预检 + 建交接单 |
| `dev-scheduler` | 排课专员 | 全校预检 + 建单 / 流转 |
| `dev-engineer` `dev-director` `dev-quality` | 工程师 / 主任 / 质量 | 图谱查询、指标、签核 |

可复现的场景（学生 C 已修 CS101/CS201，在选 DS-02）：

| 拟选 | 结果 |
|---|---|
| 学生A `DS-01` | 无冲突 |
| 学生A `OS-01` + `CN-01` | 先修缺失 + 时段冲突，给出 2 条替代（DS-02、OS-02） |
| 学生B `DS-01` | 单一先修缺失，标"待确认：重修记录是否计入" |
| 学生C `AI-01` | 容量已满，无替代 → "暂无自动替代，请联系辅导员" |
| 学生C `DM-01` | 两版规则并存（异常路径 C）→ 两版并附，转傅景裁定 |
| 学生C `PF-03` | 场地状态缺失（异常路径 A）→ 不出建议，转人工，计入 M5 |

## 接口

| 方法 | 路径 | 作用 | 角色 |
|---|---|---|---|
| POST | `/api/v1/precheck` | 冲突预检 + 解释 + 替代 + 依据 | student, counselor, scheduler |
| GET | `/api/v1/students` | 当前会话可见的学生（哈希） | student, counselor, scheduler |
| GET | `/api/v1/graph/prereq-closure?course_id=` | 先修闭包 | scheduler, engineer, director, quality |
| POST / GET / PATCH | `/api/v1/handoff[/{biz_no}]` | 交接单五要素 | counselor / scheduler 发起；scheduler / director / quality 流转 |
| GET | `/api/v1/metrics` | M1 拦截笔数、M5 场地类转人工笔数 | director, quality |
| GET | `/health` | 图谱 / 模型 / 快照新鲜度 | 无鉴权 |

所有响应统一信封：`{"ok": true, "data": {...}, "error": null}` / `{"ok": false, "data": null, "error": {"code", "msg"}}`。

## 测试

```bash
pytest                                   # 77 项：规则、接口、权限矩阵、交接单、grounding、降级
python -m tests.prompt_eval --suite golden --model qwen2.5:7b-instruct   # 需要本地 Ollama
```

- `test_guard.py`：8 角色 × 6 端点权限矩阵 + 伪造角色 / 越权 / 会话用例（≥ 64 条，覆盖技术方案"32 条权限用例"要求）
- `test_degraded.py`：停 Ollama 跑全量场景，结论 100% 不变；非本机模型地址、缺盐 → 拒绝启动
- `test_explain.py`：提示词设计 8.1 黄金样例 3/4/5/6/8 的代码侧断言

## 目录（对应技术方案 3.2）

```
app/
├── main.py              # FastAPI 装配、异常兜底、/health
├── config.py             # 读 config.yaml；STUDENT_SALT 只从环境注入；模型地址非本机拒绝启动
├── api/                  # precheck / students / graph / handoff / metrics + deps（鉴权依赖）
├── guard/                # rbac.py 角色-资源矩阵 + P5 兜底；scope.py 数据范围
├── domain/rules/         # prereq / timetable / capacity / room / rule_version —— 纯函数，唯一有权给结论
├── domain/graph/         # query.py 图谱只读查询
├── service/              # precheck 编排 / explain 解释+grounding / handoff 交接单
├── adapters/             # kg_store.py SQLite 图谱 / ollama_client.py 本地模型 / seed_snapshot.py 快照装载
├── prompts/              # p1–p6 提示词，带版本号 + CHANGELOG
└── static/index.html     # 演示页
scripts/seed_kg.py        # 装载快照
tests/                    # pytest
config.yaml               # 唯一配置入口
```

## 已知局限

- 数据为一个专业的**合成快照**（`adapters/seed_snapshot.py`），真实教务 / 学籍 / 场地三套系统的只读适配器尚未实现，图谱表结构与规则引擎不变即可接入。
- 会话为 `config.yaml` 预置 token，未对接学校统一认证；角色一律取自服务端会话，请求体里的 `role` 会被丢弃。
- P5 兜底目前是关键词分类（回复语写死），模型分类版待接入。
- 场地状态按"当前快照"判定，未做 15 分钟定时刷新；超期只在 `/health` 与响应里标 `stale`，仍给结论。
- 真实模型的黄金样例评测（`tests/prompt_eval.py`）在本机未跑过：开发环境没有安装 Ollama，无 Ollama 时该组用例自动跳过。
- 未部署到公网，只在 127.0.0.1 本机运行。
