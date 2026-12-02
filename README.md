# 虚构时区多时区日历（React + TypeScript + FastAPI + PostgreSQL）

跨地区团队安排会议的多时区日历应用。所有时区**完全依据随项目提供的虚构偏移表**
[`tz/offset_table.json`](tz/offset_table.json)，不读取/猜测浏览器时区；事件以
**UTC 整数分钟**与创建时区落库，区间左闭右开、终点严格晚于起点；显示时区切换
只改变投影。支持建日历、创建/拖拽单次会议、日/周视图、冲突提示、区间分栏布局、
零解拒绝与两解显式选择、乐观修订与 operation_id 幂等查询；并支持**有限周期系列**
（锚定本地钟点的周例会：本地不随偏移漂移、零解占位计数、两解早晚策略、单次改期/
取消墓碑、全系列修订预览与历史封存）。账号为本地虚构账号，不接真实邮箱。

---

## 1. 一键启动（Docker Compose，推荐验收方式）

要求：Docker / Docker Compose v2。

```bash
cd /workspace/133          # 仓库根目录（含 docker-compose.yml）
docker compose up --build
```

启动后：

| 服务 | 地址 | 说明 |
| --- | --- | --- |
| 前端（nginx 静态站 + `/api` 反代） | http://localhost:8080 | 应用入口 |
| 后端 FastAPI | http://localhost:8000 | 健康检查 `/api/health` |
| OpenAPI / Swagger UI | http://localhost:8000/docs | 全栈项目亦自带可运行文档 |
| PostgreSQL 18 | 容器内网 `db:5432` | 数据卷 `ftc_pgdata`；默认**不发布**宿主 5432，避免与本机已有 PG 冲突 |

后端容器入口会等待数据库健康、自动执行**幂等种子**（演示账号 + 题目场景数据），
然后启动 uvicorn。停止：`docker compose down`（加 `-v` 会清空数据卷）。

> 构建源已配置国内镜像：pip 走清华源、npm 走 npmmirror、Maven 不涉及。

---

## 2. 测试账号（本地虚构账号，密码均为 `fictional123`）

| 账号 | 显示名 | 内容 |
| --- | --- | --- |
| `ana` | Ana（跨区组织者） | 2 个日历、16 个种子事件 + 1 个周期系列（每周四 09:00，8 次），含全部题目场景（早晚密会组、贯穿长会、重复时刻双实例、跨午夜、跨区对照、今日会议） |
| `bo` | Bo（成员） | 1 个日历、2 个 FIC-GAMMA 事件 + 2 个周期系列（零解占位、回拨选晚） |
| `chen` | Chen（成员） | 1 个日历、1 个 FIC-DELTA 事件 |

也可以在登录页切换到「注册本地账号」创建新账号（用户名仅字母数字 `_.\-`，
密码 ≥6 位；注册即自动获得「我的日历」）。

**验收推荐路径**：用 `ana / fictional123` 登录 → 点右上角
「🎯 跳转 2026-01-01 锚点场景」（自动切到日视图 + `FIC-ALPHA` + 展开布局诊断）：

- 时间轴上可见红色斜纹 **不存在时段 03:00–04:00（本地 [180,240)）** 与橙色斜纹
  **重复时段 06:00–07:00（本地 [360,420)）**；
- 06:10–06:40 有两张同钟面的块：`A1 …选「早一次」`（UTC 250–280，偏移 +120）
  与 `A2 …选「晚一次」`（UTC 310–340，偏移 +60），它们在钟面投影上同格、
  被分栏算法分到不同列，互不遮挡；
- 贯穿长会「【贯穿长会】跨地区全天对齐会」UTC [0,1380) 桥接全天，
  当日布局为**单个冲突连通组、组宽 4 列**；早间 6 场、晚间 4 场密会按
  `(起点, 终点, 事件号)` 排序逐项取最小可用列；
- 跨午夜交接会 X1（23:30–次日 00:30）在 01-01 与 01-02 各有一个切片，
  两片指向同一 `uid`，UTC 在第 1380 分钟无缝拼接；
- 拖动任意会议块上下移动：开始时刻改变、**UTC 持续分钟数保持**，
  底部诊断面板记录重排片段与范围；拖动块底边可改结束时间（重新反解并核正时长）；
  若拖拽落点落在 06:00–07:00 重复窗口，同样会弹出「早一次/晚一次」选择框，
  明确选择后才提交（不会静默替你选解）；
- 空白网格按住拖出时间段 → 弹窗；把时间改成 `03:30` 会报「零解不存在」且禁止保存；
  改成 `06:30` 会出现「早一次 / 晚一次」两张候选卡，必须明确选择；
- 编辑弹窗左下角有「删除会议」（带确认与预期修订），删除后该事件所有日切片消失、
  详情接口 404，可对照 `scripts/verify_scenarios.py` 的删桥接长会一致性检查。

---

## 3. 本地开发启动（本工作区已实际执行的方式）

容器内预装运行时：Python 3.12.10（`/opt/python-3.12/bin/python3`）、
Node 22.14 / npm 10.9.2（`/opt/node-22/bin/node`、`/opt/node-22/bin/npm`）、
PostgreSQL 18（`127.0.0.1:5432`，库/用户/密码均为 `ccdev`，库 `ccdev` 已存在）。

### 3.1 后端（FastAPI + SQLAlchemy + PostgreSQL）

```bash
cd /workspace/133/backend

# 首次：创建项目专用 venv 并安装依赖（仓库内已建好 .venv 且依赖已装，可跳过）
/opt/python-3.12/bin/python3 -m venv ../.venv
../.venv/bin/pip install -r requirements.txt

# 初始化表结构并写入幂等种子（对 ccdev 库）
../.venv/bin/python -m app.seed
# 如需重建演示账号数据：../.venv/bin/python -m app.seed --reset

# 启动 API（http://127.0.0.1:8000，文档 /docs）
../.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

可用环境变量覆盖：`DATABASE_URL`（默认
`postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev`）、
`TZ_TABLE_PATH`（默认自动定位仓库根 `tz/offset_table.json`）、`CORS_ORIGINS`。

### 3.2 前端（React 18 + TypeScript + Vite）

```bash
cd /workspace/133/frontend

# 安装依赖（node_modules 已安装；若 npm 缓存目录 /home/node/.npm 因属主问题报 EACCES，
# 改用可写缓存：npm_config_cache=/tmp/npm-cache npm install）
/opt/node-22/bin/npm install

# 开发服务器 http://127.0.0.1:5173 ，/api 自动代理到 127.0.0.1:8000
/opt/node-22/bin/npm run dev

# 类型检查 + 生产构建（产物 frontend/dist）
/opt/node-22/bin/npm run build
```

生产形态也可用任意静态服务器托管 `frontend/dist`，并把 `/api` 反代到后端
（容器镜像已内置 nginx 配置 `frontend/nginx.conf`）。

---

## 4. 验证方式与实际执行结论

> 以下命令均在本容器内**实际运行过**，结论为真实输出；完整逐项报告见
> [`VERIFICATION_REPORT.md`](VERIFICATION_REPORT.md)（由脚本生成）。

### 4.1 后端自动化测试（51 项全部通过）

```bash
cd /workspace/133/backend
DATABASE_URL=postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev_test \
  ../.venv/bin/python -m pytest tests/ -q
# 结果：51 passed
```

`tests/` 覆盖：偏移表两个锚点的精确反解（`[180,240)` 零解、
`[360,420)` 两解 UTC 270/330）、覆盖范围外不回退、跨午夜切片 UTC↔本地一致性、
布局排序/最小可用列/半开边界/组宽/删桥拆组/拖动重排、API 全流程
（注册登录、零解 422、两解 409+候选、修订冲突 409 不覆盖、operation_id
幂等回放与按号查询、拖动保时长、跨午夜两片、切时区投影不变、冲突不拒绝、
跨账号隔离）、种子场景与删除桥接长会一致性；以及**周期系列 22 项**
（`test_recurrence.py` 11 项纯引擎 + `test_series_api.py` 11 项 HTTP）：
计数边界与零解占位、星期多选、隔周、两解早晚策略、永久实例键、
窗外移入/窗内取消/改出窗外、冻结实例不随偏移重算、修订按候选序号对应、
无法对应不拼接、预览令牌防过期、100 次系列翻月、偏移变更预览历史保持。
测试使用独立库 `ccdev_test`，每用例清表。

### 4.2 前端核心逻辑测试与构建（20 项全部通过）

```bash
cd /workspace/133/frontend
./node_modules/.bin/vitest run      # 结果：Test Files 3 passed，Tests 20 passed
./node_modules/.bin/tsc --noEmit    # 结果：0 error
./node_modules/.bin/vite build      # 结果：built，dist 产出 index.html + assets
```

TS 引擎是 Python 引擎的同语义镜像，测试直接读取仓库根同一份
`tz/offset_table.json`，钉住锚点事实与布局拓扑；布局测试额外断言
「同一连通组内每条片段的渲染列分母 `cols` 必须等于组宽」并模拟渲染矩形
校验垂直交叠片段水平不重叠（回归曾出现先处理片段用未定型列数导致长会
全宽覆盖、A1/A2 重叠的问题）。

### 4.3 端到端场景脚本（对运行中的真实服务发 HTTP，62 项全部通过）

先按 3.1 启动后端并确保已 `python -m app.seed`，然后：

```bash
cd /workspace/133
.venv/bin/python scripts/verify_scenarios.py
# 结果：SUMMARY: 62 passed, 0 failed；报告写入 VERIFICATION_REPORT.md
# 对 Docker/nginx 验收：BASE_URL=http://localhost:8080 .venv/bin/python scripts/verify_scenarios.py
```

脚本实测：锚点反解接口数值；种子日 13 切片/单组宽 4/零遮挡；A1/A2 保存的
实际 UTC；跨午夜两片在 1380 拼接；Alpha/Beta 投影差异而 UTC 不变；
临时拓扑上拖动 +60 分钟时长保持、拖动改结束后时长核正（60→105）、
逐列校验无遮挡并记录重排键；零解 422、两解 409 带候选、选早/晚写入 270/330；
预期修订匹配成功、旧修订 409 且标题不被覆盖；operation_id 重试回放同一 uid、
`GET /api/operations/{id}` 可查首次结果、同号不同载荷 409；删除桥接长会后
404、分组由 2 拆为 3 且零遮挡、剩余分片 UTC 全部落在事件记录内、跨午夜两片
一致；临时日历级联清理（跑完库内仍为 3 用户/4 日历/19 种子事件）。

### 4.4 浏览器交互说明

本容器内没有可用的无头浏览器，因此**未执行真实鼠标点击的浏览器自动化**；
UI 的正确性由 `tsc` 严格类型检查、生产构建、Vite dev 服务与 `/api` 代理冒烟、
前后端同构的引擎/布局单测（12 项，含「组内 cols 必须统一为组宽、渲染矩形
两两不重叠」回归）、用真实服务网格数据驱动前端布局的一次性探针（结果与后端
Python 报告逐键一致：L=0/4、A1=1/4、A2=2/4）以及 37 项 HTTP E2E 共同保证。
独立代码审查曾发现前端布局镜像在组宽定型前写入 `cols` 导致长会全宽覆盖、
A1/A2 重叠的 P0 缺陷，已修复并由上述回归测试与探针锁定。建议验收方按第 2 节
路径在浏览器中手工拖拽确认（交互代码位于
`frontend/src/components/DayColumn.tsx`、`EventModal.tsx`、
`AmbiguousChoiceDialog.tsx`）。

---

## 5. 时区与布局模型（题目要点的实现位置）

- **唯一偏移表**：[`tz/offset_table.json`](tz/offset_table.json)。坐标为自
  `epoch_utc=2026-01-01T00:00Z` 起算的 UTC 整数分钟；段为左闭右开
  `[start_utc_min, end_utc_min)`，`offset_min` 为整数分钟偏移；
  本地墙钟坐标 `local = utc + offset`。
  - `FIC-ALPHA`：`[-720,120) +60`、`[120,300) +120`（UTC 120 跳变，
    本地 `[180,240)` 空缺）、`[300,2103840) +60`（UTC 300 回拨，
    本地 `[360,420)` 重复，390 → UTC 270/+120 与 330/+60）。
    覆盖窗延至 2030-01-01（2103840 = 1461 天），保证 100 次周系列全程可展开；
    锚点跳变事实（段 1/2 与段 3 起点 300）保持不变。
  - 另有 `FIC-BETA`（+420 恒定）、`FIC-GAMMA`（-300 恒定）、
    `FIC-DELTA`（600/1200 双跳变）。覆盖范围外抛 `OutOfCoverage`，
    前后端均不回退浏览器时区。
- **反解语义**（`backend/app/tzengine.py` 与 `frontend/src/core/tz.ts` 同构）：
  对每个偏移段求墙钟区间包含关系；0 解 → `422 LOCAL_TIME_NONEXISTENT`；
  2 解且未选择 → `409 LOCAL_TIME_AMBIGUOUS` 并返回候选；
  前端弹窗提供「早一次/晚一次」显式选择，保存所选实际 UTC。
- **存储**：`events` 表保存 `uid`（唯一身份）、数值 `id`（事件号）、
  `start_utc_min/end_utc_min/duration_min`（BigInteger 整数分钟，
  CHECK 由服务层保证 end>start）、`created_zone_id`、`revision`。
- **切片**：`slice_event_to_day` 按显示区本地日界把事件投影拆分；
  跨午夜产生多日切片、同一 `uid`；每个几何片段的 UTC 端点随墙钟裁剪严格反推，
  保证 `local - utc = offset` 一致；回拨导致同一日内两段投影保留在同一
  slice 的 `geometry` 中。`GET /api/calendar/grid?zone_id=&start_date=&days=`
  返回每日 `slices`、异常带 `anomalies`、服务端布局报告与 UTC 冲突对。
- **分栏布局**（`backend/app/layout.py` / `frontend/src/core/layout.ts`）：
  半开交叠 `a.start < b.end && b.start < a.end`（end==next.start 不交叠）；
  交叠图并查集得到冲突连通组；组内按 `(start, end, event_no, key)` 排序，
  逐项取最小可用列（某列末段终点 ≤ 当前起点即可复用）；组列宽 = 贪心列数
  = 最大同时占用；`validate_layout_no_occlusion` 校验同列不遮挡与列数一致；
  `relayout_diff` 记录拖动/删桥前后列、组与几何变化。前端采用
  「每日全算、拖动后整日重排」路线（题目允许），诊断面板展示分组与重排范围。
- **冲突提示**：创建/编辑/移动响应返回 `conflicts`，网格用 UTC 真实交叠对
  标记红色冲突块；冲突不拒绝保存。
- **并发与幂等**：写请求可带 `operation_id`（或 `X-Operation-Id` 头）；
  `operations` 表记录请求哈希与首次响应，同号同载荷回放、同号异载荷 409；
  响应未知时 `GET /api/operations/{operation_id}` 查询。编辑携带
  `expected_revision`，不匹配返回 `409 REVISION_CONFLICT` 与当前事件，
  不覆盖旧数据；前端弹窗据此提示并加载最新版本。

### 5.1 有限周期系列（周例会不漂移、单次改期、全系列修订）

规则只含五要素（外加固定 UTC 时长与两解策略），实现于
`backend/app/recurrence.py`（前端镜像 `frontend/src/core/recurrence.ts`）：

| 要素 | 字段 | 说明 |
| --- | --- | --- |
| 锚定本地日期时间 | `anchor_date` + `anchor_minute` | 墙钟轴锚点，其星期必须在集合内 |
| 源时区 | `zone_id` | 虚构偏移表中的区，反解全部依据创建时的表 |
| 周间隔 | `interval_weeks` | 正整数，每隔 N 周 |
| 星期集合 | `weekdays` | ISO 1..7，可多选，按日期先后展开 |
| 次数 | `occurrence_count` | 正整数；**按原始候选计，含零解跳过/取消候选** |

- **本地不漂移**：每候选的原本地日期时间恒为锚点钟点；通过偏移表反解 UTC。
  源区偏移 +60→+120 后，本地仍 09:00、UTC 从 08:00 变 07:00（E2E 已钉）。
- **反解三态**：零解标 `skipped`（不产生 UTC 区间，但占候选序号）；两解按系列
  显式 `ambiguity_policy`（`earlier`/`later`）取解；唯一解直接采用。
- **永久实例键**：`S<系列号>:<原本地绝对分钟>`，由系列号与原本地日期时间构成，
  与反解出的 UTC 无关。单次改期只用该键覆盖新 UTC 区间，**绝不以新日期为键**；
  取消保存墓碑（`series_exceptions.kind=cancel`）。因此把第四次改到第二次同日、
  即使起点完全相同，页面也保留两个不同实例、布局分到不同列、绝不合并。
- **固定 UTC 时长**：`duration_min` 为固定 UTC 分钟数；改期表单默认沿用。
- **动态展开 + 冻结行**：未确认实例每次按当前偏移表现算（按窗逐次生成，少存
  远期实例）；一旦被改期/取消或落在修订 cutover 之前，解释写入
  `recurrence_instances` 冻结，偏移资料变更也不重算。窗口展开两路都覆盖：
  窗外原候选被例外改进当前窗口、原在窗内被改出去（改期按生效区间判窗、墓碑按
  原区间留痕）。
- **全系列修订**：`POST /api/series/{uid}/revision-preview` 先返回旧→新对应关系
  （严格按**候选序号**第 N 次↔第 N 次，不按当前排序拼接）、无法对应清单与
  cutover；确认时 `carry_exceptions` 明确选择保留可携带例外或清除全部，
  存在无法对应例外却要求携带时 409 挂起人工处理；`preview_token` 防止过期提交。
  提交即新建 `series_revisions` 行，旧修订保留可回包；cutover 前历史实例（含
  其例外）原样封存并保持原 UTC 解释。
- **偏移资料变更预览**：`POST /api/series/{uid}/offset-preview` 接收假设偏移段，
  只预览未来实例的 UTC 变化，冻结/历史已确认会议保持原 UTC，不落库。
- 系列实例在网格中复用普通事件的同一套切片/分栏/冲突管线（切片带
  `kind=series`、`instance_key`），实例块只读、点击打开单次操作弹窗。

## 6. 主要 API（OpenAPI：http://localhost:8000/docs）

`POST /api/auth/register|login`、`GET /api/auth/me`、`POST /api/auth/logout`；
`GET/POST /api/calendars`、`PATCH/DELETE /api/calendars/{id}`；
`GET /api/tz/table`、`GET /api/tz/zones`、`POST /api/tz/resolve-local`、
`GET /api/tz/utc-to-local`；
`GET /api/events`、`GET/POST /api/events`、`PATCH /api/events/{uid}`、
`POST /api/events/{uid}/move`、`DELETE /api/events/{uid}`；
`GET /api/calendar/grid`、`GET /api/calendar/day-layout`；
`GET /api/operations/{operation_id}`；`GET /api/health`。

有限周期系列（写操作同样支持 `operation_id` 幂等）：

- `GET/POST /api/series`、`GET /api/series/{uid}`（含规则、候选、全部修订、例外、冻结实例）；
- `POST /api/series/{uid}/revision-preview`（旧→新候选对应关系、无法对应清单、preview_token）；
- `POST /api/series/{uid}/revision`（确认新系列修订，`carry_exceptions` 明确保留/清除）；
- `POST /api/series/{uid}/instances/{instance_key}/reschedule`（单次改期，新 UTC 区间覆盖）；
- `POST /api/series/{uid}/instances/{instance_key}/cancel`（取消，保存墓碑）；
- `DELETE /api/series/{uid}/instances/{instance_key}/exception`（撤销单次例外）；
- `POST /api/series/{uid}/offset-preview`（偏移资料变更预览，历史保持原 UTC）。

除注册/登录/健康检查外均需 `Authorization: Bearer <token>`。

## 7. 目录结构

```
133/
├── docker-compose.yml          # db + backend + frontend 一键编排
├── .dockerignore
├── tz/offset_table.json        # 唯一虚构偏移表（前后端共用的事实源）
├── scripts/verify_scenarios.py # 37 项端到端场景验证，产出 VERIFICATION_REPORT.md
├── VERIFICATION_REPORT.md      # 最近一次实际验证报告
├── backend/
│   ├── Dockerfile  entrypoint.sh  requirements.txt
│   ├── tests/                  # pytest 51 项（引擎/布局/API/种子场景/周期系列）
│   └── app/
│       ├── main.py config.py database.py models.py schemas.py
│       ├── security.py deps.py operations.py
│       ├── tzengine.py         # 时区引擎（权威）
│       ├── recurrence.py       # 有限周期系列展开/修订预览引擎（权威）
│       ├── series_service.py   # 系列领域服务（例外/修订/冻结/窗口收集）
│       ├── layout.py           # 分组分栏与重排差异
│       ├── calendar_service.py # 领域服务/切片/冲突（网格并入系列实例）
│       ├── seed.py             # 幂等种子（--reset 重建演示账号）
│       └── routers/            # auth/calendars/tz/events/series/calendar_view/operations
└── frontend/
    ├── Dockerfile nginx.conf .dockerignore package.json vite.config.ts vitest.config.ts
    └── src/
        ├── main.tsx App.tsx styles.css
        ├── api/client.ts
        ├── core/tz.ts layout.ts recurrence.ts  # 与 Python 同构的引擎/布局/系列
        ├── core/*.test.ts                      # vitest 20 项
        ├── calendar/viewUtils.ts
        ├── utils/date.ts
        └── components/                  # Login/TopBar/Sidebar/CalendarGrid/DayColumn/EventBlock
                                        # EventModal/SeriesCreateModal/InstanceModal/
                                        # SeriesEditModal/AmbiguousChoiceDialog/Diagnostics
```
