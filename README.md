# 排课选课冲突前置校验系统 · MVP

> 项目：知行职业学院 · 排课选课与教务协作（FDE 九阶段训练案例）
> **选题相关代码在本仓库根目录**：`app/`（接口、规则引擎、图谱存储）、`scripts/`、`tests/`；课程各阶段材料在 `docs/`。
> 施工图：[`docs/技术方案.md`](docs/技术方案.md) · [`docs/提示词.md`](docs/提示词.md)
> 定位：**只读核对**。不替学生选课、不改成绩、不改培养计划；需要人工处理时只建交接单，不执行任何变更。

把冲突校验从"选课提交之后"前置到"提交之前"：输入学生与拟选开课班 → 规则引擎判定 → 本地模型解释 → grounding 校验 → 交接单。

## 快速开始

要求 **Python 3.11+**（见 `pyproject.toml`）。依赖分运行期（`requirements.txt`）与开发/测试（`requirements-dev.txt`）两套；需要可复现环境时用带哈希的 `requirements.lock.txt`。

先创建虚拟环境，再按终端选一种激活并注入盐：

```powershell
# Windows PowerShell
python -m venv .venv
.venv\Scripts\Activate.ps1
$env:STUDENT_SALT = "换成你自己的随机盐"
```

```bash
# macOS / Linux / Git Bash
python -m venv .venv
source .venv/bin/activate
export STUDENT_SALT="换成你自己的随机盐"
```

安装、装载、启动：

```bash
python -m pip install -r requirements-dev.txt   # 或 -r requirements.lock.txt（哈希校验，可复现）
python -m scripts.seed_kg                       # 装载一个专业的知识图谱快照到 data/kg.db
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

> **盐值一致性（重要）**：`STUDENT_SALT` 必须由环境变量显式注入，`scripts/seed_kg.py` 已移除默认盐；**装载种子与启动服务必须使用同一个盐**，否则 `student_ref` 不一致，会出现学生列表为空、已修记录读不到、误报先修冲突。示例见 `.env.example`，真实盐值不要提交。

打开 http://127.0.0.1:8000 ，选身份 → 选学生 → 勾开课班 → 提交预检。`/docs` 是自动生成的接口文档。

**没有 Ollama 也能跑**：模型不可用时预检自动降级为规则模板，结论完全不变（`degraded=true`）。
要接真实模型：本机安装 Ollama 并 `ollama pull qwen2.5:7b-instruct`；启动时会同时校验服务连通性与 `llm.model` 指定的模型是否已拉取，同名不同 tag 的模型不会被当作可用。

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
| 学生A `OS-01` + `CN-01` | 先修缺失 + 时段冲突，给出 1 条可执行替代（DS-02）；OS-02 同样要求 CS201，已被替代班的先修复检排除 |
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
| GET | `/api/v1/metrics` | M1 分子计数、M5 场地类转人工事件数（运营计数，非验收比率） | director, quality |
| GET | `/health` | 图谱 / 模型 / 快照新鲜度 / 超时与留存配置 | 无鉴权 |

交接单终审边界：`待签核 → 已闭环` 只能由教务主任完成，`signed_by` 与 `confirmed_at` 由服务端会话生成；读取与修改交接单均按 `student_ref` 校验数据范围。

所有响应统一信封：`{"ok": true, "data": {...}, "error": null}` / `{"ok": false, "data": null, "error": {"code", "msg"}}`。

## 测试

```bash
pytest                                   # 87 项：规则、接口、权限矩阵、交接单、grounding、降级、运行可靠性
python -m tests.prompt_eval --suite golden --model qwen2.5:7b-instruct   # 需要本地 Ollama
```

- `test_guard.py`：8 角色 × 6 端点权限矩阵 + 伪造角色 / 越权 / 会话 / 跨班读取 / 越权闭环 / 服务端签核用例
- `test_degraded.py`：停 Ollama 跑全量场景，结论 100% 不变；非本机模型地址、缺盐 → 拒绝启动
- `test_explain.py`：提示词设计 8.1 黄金样例 3/4/5/6/8 的代码侧断言
- `test_ops.py`：请求硬超时 504、90 天留存清理、指标口径标注、交接单单调编号

CI 见 `.github/workflows/ci.yml`：Python 3.11/3.12/3.13 矩阵，按锁文件哈希安装 + `pip check` + `compileall` + pytest，另有 `pip-audit` 依赖漏洞扫描；依赖更新由 `.github/dependabot.yml` 每周发起。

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
scripts/seed_kg.py        # 装载快照（需显式 STUDENT_SALT）
scripts/purge_expired.py  # 按 privacy.retention_days 显式清理过期审计/事件/交接单
tests/                    # pytest
config.yaml               # 唯一配置入口
pyproject.toml            # Python 版本与依赖口径
requirements*.txt         # 运行 / 开发依赖 + 带哈希锁文件
.github/                  # CI 工作流与 Dependabot
SECURITY.md               # 安全说明与问题报告渠道
```

## 已知局限

- 数据为一个专业的**合成快照**（`adapters/seed_snapshot.py`），真实教务 / 学籍 / 场地三套系统的只读适配器尚未实现，图谱表结构与规则引擎不变即可接入。
- 会话为 `config.yaml` 预置 token，未对接学校统一认证；角色一律取自服务端会话，请求体里的 `role` 会被丢弃。
- P5 兜底目前是关键词分类（回复语写死），模型分类版待接入。
- 场地状态按"当前快照"判定，未做 15 分钟定时刷新；超期只在 `/health` 与响应里标 `stale`，仍给结论。
- 真实模型的黄金样例评测（`tests/prompt_eval.py`）在本机未跑过：开发环境没有安装 Ollama，无 Ollama 时该组用例自动跳过；当前只覆盖 4 项模型测试，`docs/提示词.md` 中 20 条黄金样例与 ≥90% 通过率是**设计目标而非已取得的评测结论**。
- `/api/v1/metrics` 的 M5 当前是"场地类转人工事件数"运营计数，不是技术方案定义的"错误建议率"；闭环已写入 `confirmed_at`，但缺少复核记录与分母，M2/M5 的验收比率尚未实现。
- `privacy.retention_days=90` 已由 `scripts/purge_expired.py` 落实为显式清理，服务不会在请求链路上自动删除数据。
- 分支保护、提交签名、学校统一认证、P5 模型分类、静态适配器接入仍属后续待办；详见 `SECURITY.md` 与 `docs/综合项目系统安全评估报告.md` 末尾的复核记录。
- 未部署到公网，只在 127.0.0.1 本机运行。

## 本次更新内容（与代码审查建议对齐）

| 范围 | 变更 |
|---|---|
| 权限与签核 | 交接单读取/修改按 `student_ref` 校验数据范围；闭环仅主任可做；`signed_by`/`confirmed_at` 由服务端生成；跨班读取、代签、越权闭环补回归测试 |
| 规则与替代 | 替代班重新通过先修、条款版本、学期、容量、场地、时段检查；人工情形统一不出建议；`room_state` 按判定日过滤；零生效条款版本转人工；缺时段数据不再 500 |
| 配置与可靠性 | `request_timeout_s` 落实为请求硬超时中间件（504）；`retention_days` 进入 `Settings` 并提供清理脚本；模型探活校验指定模型；交接单改用单调序号表；M1/M5 明确标注为运营计数 |
| 依赖与治理 | `pytest>=9.0.3`（GHSA-6w46-j5rx-g56g）、运行/开发依赖分离、Python 3.11+ 声明、带哈希锁文件、CI + pip-audit、Dependabot、SECURITY.md、.gitignore 补充 |
| 文档 | README、`docs/提示词.md`、`docs/技术方案.md`、`docs/综合项目系统安全评估报告.md` 同步修订 |

仓库名 `FDE-assignmaent` 疑似拼写错误，以及 GitHub 后台的分支保护设置，均未在本次代码更新中改动。
