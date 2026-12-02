# 端到端场景验证报告

- 执行时间：2026-12-02 09:06:01 UTC
- 目标服务：`http://127.0.0.1:8000`
- 运行批次：`c111ffca`
- 结果：**62 通过 / 0 失败**

| # | 检查项 | 结果 | 细节 |
| --- | --- | --- | --- |
| 1 | 健康检查 /api/health | ✅ PASS | status=200 db=ok |
| 2 | 测试账号登录 ana | ✅ PASS | status=200 |
| 3 | 虚构账号 bo 可登录 | ✅ PASS |  |
| 4 | 虚构账号 chen 可登录 | ✅ PASS |  |
| 5 | 偏移表 Alpha 锚点段 (120:+60→+120, 300:+120→+60) | ✅ PASS | [(-720, 120, 60), (120, 300, 120), (300, 2103840, 60)] |
| 6 | 本地[180,240) 不存在：180/200 零解 | ✅ PASS | m180=0 m200=0 m240=[{'utc_min': 120, 'offset_min': 120, 'segment_index': 1, 'utc_label': '2026-01-01T02:00Z', 'local_label': '2026-01-01 04:00'}] |
| 7 | 本地[360,420) 重复：360/390 两解且为 utc 270(+120)/330(+60) | ✅ PASS | 390->[(270, 120), (330, 60)] |
| 8 | ana 账号种子数据齐备（16 个；全库 19 个含 bo/chen） | ✅ PASS | ana seed events=16 |
| 9 | 种子日切片数=13 | ✅ PASS | slices=13 |
| 10 | 种子日布局零遮挡（服务端校验） | ✅ PASS | [] |
| 11 | 种子日为单连通组且组宽=4（长会+早间峰值3） | ✅ PASS | groups=[(0, 4)] |
| 12 | 种子日异常带 gap[180,240]/fold[360,420] | ✅ PASS |  |
| 13 | 重复时刻双实例保存所选实际时刻 | ✅ PASS | A1=250-280 A2=310-340 L=0-1380 |
| 14 | 跨午夜会切两片且同 uid、UTC 在 1380 拼接 | ✅ PASS | slices=[('2026-01-01', 1350, 1380), ('2026-01-02', 1380, 1410)] |
| 15 | 切显示时区只改投影（ZB1 Alpha 05:00-06:00 / Beta 10:00-11:00，UTC 不变） | ✅ PASS | alpha=300-360 beta=600-660 |
| 16 | 拖动前布局零遮挡且单组宽3（长会+峰值2） | ✅ PASS | problems=[] groups=[(0, 3)] |
| 17 | 拖动移动成功且保留原 UTC 时长 | ✅ PASS | duration=60 conflicts=2 |
| 18 | 拖拽改结束：结束 UTC 更新且时长重新核正 | ✅ PASS | status=200 duration=105 |
| 19 | 拖动后布局零遮挡 | ✅ PASS | [] |
| 20 | 重排范围已记录且被拖片段落点正确 | ✅ PASS | changed_keys=['3dd9fda894b14b95b630e282929785eb@2026-01-10'] 被拖片段新墙钟=630-735 |
| 21 | 拖动后同列无遮挡（逐列校验） | ✅ PASS | [] |
| 22 | 零解本地时间创建被拒绝(422) | ✅ PASS | status=422 |
| 23 | 两解未明确选择返回409并带候选 | ✅ PASS |  |
| 24 | 两解显式选择后保存实际时刻 | ✅ PASS | early=270 late=330 |
| 25 | 带 operation_id 创建成功且 revision=1 | ✅ PASS |  |
| 26 | 预期修订匹配时编辑成功(revision=2) | ✅ PASS |  |
| 27 | 旧修订标签保存冲突(409)且不覆盖 | ✅ PASS | stale_status=409 title=修订后标题 rev=2 |
| 28 | 同操作号重试回放同一结果 | ✅ PASS |  |
| 29 | 响应未知可按操作号查询 | ✅ PASS | query_status=200 |
| 30 | 同操作号不同载荷被拒绝(409) | ✅ PASS |  |
| 31 | 删除前桥接长会连接早晚密会（桥接组宽3），跨午夜片独立成组（共2组） | ✅ PASS | groups=[(0, 3, 5), (1, 1, 1)] |
| 32 | 删除桥接长会成功 | ✅ PASS |  |
| 33 | 删除后详情 404 | ✅ PASS |  |
| 34 | 删除后桥接断开、重新拆分为早晚等多个组且零遮挡 | ✅ PASS | groups_after=[(0, 2, 540, 620), (1, 2, 1140, 1220), (2, 1, 1410, 1440)] problems=[] |
| 35 | 删除后分片不再包含长会 | ✅ PASS |  |
| 36 | 详情/分片/服务端UTC记录一致（含跨午夜两片） | ✅ PASS | x_slices=2 |
| 37 | 系列创建成功且次数=6（本地恒09:00） | ✅ PASS | status=201 {"series":{"id":27,"uid":"ba7d247be3834613b1db63a400d4e21d","calendar_id":16,"title":"验证-每周四09:00例会","description":"","current_revision_no":1,"created_at":"2026-12-02T09:06:00.734975+00:00","updated_a |
| 38 | 源区09:00例会：本地恒09:00，+60 时 UTC=当日08:00（50880） | ✅ PASS | first=50880 off=60 |
| 39 | 偏移变更预览可计算（先预览不落库） | ✅ PASS | {"zone_id":"FIC-ALPHA","current_signature":"d4cdc0cf31aeec18","alternate_signature":"5485280a209f768e","anchor_local_minute_rule":{"anchor_date":"2026-02-05","anchor_minute":540,"zone_id":"FIC-ALPHA", |
| 40 | 偏移 +60→+120：本地仍09:00，UTC 08:00→07:00 | ✅ PASS | new_utc=60900 local=61020 |
| 41 | 偏移变更前的候选 UTC 保持 08:00 不重算 | ✅ PASS | first=50880 |
| 42 | 第四次改期到第二次同日同起点成功 | ✅ PASS | {"exception":{"id":20,"series_id":27,"revision_no":1,"instance_key":"S000027:81180","candidate_no":4,"original_local_min":81180,"kind":"reschedule","new_start_utc_min":60960,"new_end_utc_min":61020,"n |
| 43 | 同操作号重试不生成第二条例外 | ✅ PASS | exceptions=1 |
| 44 | 同日同起点保两个不同实例，不因开始相同合并 | ✅ PASS | pair=[('S000027:61020', 540), ('S000027:81180', 540)] |
| 45 | 同开始双实例布局零遮挡（分属不同列） | ✅ PASS | [] |
| 46 | 窗外原候选被改进当前窗口（按实例键出现） | ✅ PASS |  |
| 47 | 窗内被取消：保存墓碑且不再渲染 | ✅ PASS |  |
| 48 | 星期多选按日期先后展开 | ✅ PASS | ['2026-02-02', '2026-02-04', '2026-02-09', '2026-02-11'] |
| 49 | 重时早晚策略：earlier=270 / later=330 | ✅ PASS |  |
| 50 | 零解候选标 skipped 但计入次数（序号 1/2/3） | ✅ PASS |  |
| 51 | 次数边界：0 次被 422 拒绝（Pydantic/规则校验） | ✅ PASS | status=422 |
| 52 | 锚点星期不在集合被 422 拒绝 | ✅ PASS | status=422 |
| 53 | 修订预览列出旧→新对应关系 | ✅ PASS |  |
| 54 | 修订提交成功（r2），可携带例外数与预览一致 | ✅ PASS | {"series":{"id":27,"uid":"ba7d247be3834613b1db63a400d4e21d","calendar_id":16,"title":"验证-每周四09:00例会","description":"","current_revision_no":2,"created_at":"2026-12-02T09:06:00.734975+00:00","updated_a |
| 55 | 旧系列修订仍可回包（r1+r2） | ✅ PASS |  |
| 56 | 修订后实例键仍为 系列号+原本地日期时间 | ✅ PASS |  |
| 57 | 100 次系列创建成功 | ✅ PASS | {"series":{"id":32,"uid":"91c69f379047455b8b0267d325b30bd0","calendar_id":16,"title":"验证-100次例会","description":"","current_revision_no":1,"created_at":"2026-12- |
| 58 | 100 次系列翻月展开且重复查询实例键稳定 | ✅ PASS | window_counts=[('2026-03-01', 4), ('2026-04-01', 5), ('2026-05-01', 4), ('2026-06-01', 4)] unique_keys=17 |
| 59 | 100 次系列取消单次成功（墓碑） | ✅ PASS |  |
| 60 | 取消后改锚点：修订成功且携带该墓碑、记录封存/更新范围 | ✅ PASS | status=200 carried=[{'candidate_no': 2, 'old_instance_key': 'S000032:101340', 'new_instance_key': 'S000032:101400', 'old_original_local_min': 101340, 'new_original_local_min': 101400, 'old_date': '2026-03-12', 'new_date': '2026-03-12', 'exception_kind': 'cancel', 'new_start_utc_min': None, 'new_end_ |
| 61 | 改锚点后未取消实例本地变为10:00（UTC 随动） | ✅ PASS | local=91320 |
| 62 | 临时日历清理（级联删除事件与系列） | ✅ PASS |  |
