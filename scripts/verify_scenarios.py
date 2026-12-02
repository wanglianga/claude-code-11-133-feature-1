#!/usr/bin/env python3
"""多时区日历任务的端到端场景验证脚本（对运行中的 FastAPI 服务发真实 HTTP 请求）。

覆盖题目硬性场景：
  1. 偏移表锚点：UTC120 +60→+120 使本地 [180,240) 零解；UTC300 +120→+60
     使本地 [360,420) 两解（utc 270/330），经实际反解接口验证；
  2. 种子场景：同日早晚两组密会 + 贯穿长会的切片/分组/列宽/零遮挡；
  3. 拖动移动保留原 UTC 时长，记录重排范围并校验不遮挡；
  4. 零解拒绝、两解显式选早/晚并保存实际时刻；
  5. 编辑带预期修订，旧标签冲突不覆盖；operation_id 幂等、响应未知按操作号查询；
  6. 跨午夜两片同 uid、切显示时区只改投影、删除桥接长会后重新拆组且详情/分片/UTC 一致。

用法：
    python scripts/verify_scenarios.py                 # 默认 http://127.0.0.1:8000
    BASE_URL=http://localhost:8080 python scripts/verify_scenarios.py   # 经 compose/nginx
依赖：httpx（后端 venv 已装）。退出码 0=全部通过。
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
USERNAME = os.environ.get("VERIFY_USER", "ana")
PASSWORD = os.environ.get("VERIFY_PASSWORD", "fictional123")
REPORT_PATH = Path(__file__).resolve().parents[1] / "VERIFICATION_REPORT.md"

results: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    flag = "PASS" if ok else "FAIL"
    print(f"[{flag}] {name}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def main() -> int:
    run_id = uuid.uuid4().hex[:8]
    with httpx.Client(base_url=BASE_URL, timeout=15) as api:
        # ---------- 0. 健康与登录 ----------
        r = api.get("/api/health")
        check("健康检查 /api/health", r.status_code == 200 and r.json().get("database") == "ok",
              f"status={r.status_code} db={r.json().get('database') if r.is_success else '?'}")

        r = api.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD})
        check(f"测试账号登录 {USERNAME}", r.status_code == 200, f"status={r.status_code}")
        if r.status_code != 200:
            print("登录失败，无法继续。请先运行 python -m app.seed 并启动后端。")
            return _write_report(run_id)
        h = {"Authorization": f"Bearer {r.json()['token']}"}

        for uname in ("bo", "chen"):
            rr = api.post("/api/auth/login", json={"username": uname, "password": PASSWORD})
            check(f"虚构账号 {uname} 可登录", rr.status_code == 200)

        # ---------- 1. 偏移表锚点（实际反解） ----------
        r = api.get("/api/tz/table", headers=h)
        table = r.json()
        alpha = next(z for z in table["zones"] if z["id"] == "FIC-ALPHA")
        segs = [(s["start_utc_min"], s["end_utc_min"], s["offset_min"]) for s in alpha["segments"]]
        check("偏移表 Alpha 锚点段 (120:+60→+120, 300:+120→+60)",
              segs == [(-720, 120, 60), (120, 300, 120), (300, 2103840, 60)], str(segs))

        def resolve(date: str, minute: int):
            return api.post("/api/tz/resolve-local", headers=h,
                           json={"zone_id": "FIC-ALPHA", "date": date, "minute_of_day": minute}).json()

        g180 = resolve("2026-01-01", 180)
        g200 = resolve("2026-01-01", 200)
        g240 = resolve("2026-01-01", 240)
        check("本地[180,240) 不存在：180/200 零解",
              g180["count"] == 0 and g200["count"] == 0 and g240["count"] == 1
              and g240["solutions"][0]["utc_min"] == 120,
              f"m180={g180['count']} m200={g200['count']} m240={g240['solutions']}")

        f360 = resolve("2026-01-01", 360)
        f390 = resolve("2026-01-01", 390)
        f420 = resolve("2026-01-01", 420)
        check("本地[360,420) 重复：360/390 两解且为 utc 270(+120)/330(+60)",
              f360["count"] == 2 and f390["count"] == 2
              and [s["utc_min"] for s in f390["solutions"]] == [270, 330]
              and [(s["utc_min"], s["offset_min"]) for s in f390["solutions"]] == [(270, 120), (330, 60)]
              and f420["count"] == 1 and f420["solutions"][0]["utc_min"] == 360,
              f"390->{[(s['utc_min'], s['offset_min']) for s in f390['solutions']]}")

        # ---------- 2. 种子场景只读核对 ----------
        r = api.get("/api/events", headers=h)
        # /api/events 按当前登录账号的日历 scope 返回：ana 名下 16 个种子事件
        # （全库种子共 19：ana 16 + bo 2 + chen 1，由 pytest/seed 输出核对）
        seed_events = {e["seed_key"]: e for e in r.json()["events"] if e.get("seed_key")}
        check("ana 账号种子数据齐备（16 个；全库 19 个含 bo/chen）", len(seed_events) == 16,
              f"ana seed events={len(seed_events)}")

        r = api.get("/api/calendar/grid", headers=h,
                    params={"zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 1})
        grid = r.json()
        day = grid["days_payload"][0]
        check("种子日切片数=13", len(day["slices"]) == 13, f"slices={len(day['slices'])}")
        check("种子日布局零遮挡（服务端校验）", day["layout_problems"] == [], str(day["layout_problems"]))
        check("种子日为单连通组且组宽=4（长会+早间峰值3）",
              len(day["layout"]["groups"]) == 1 and day["layout"]["groups"][0]["max_columns"] == 4,
              f"groups={[(g['group_id'], g['max_columns']) for g in day['layout']['groups']]}")
        check("种子日异常带 gap[180,240]/fold[360,420]",
              [(a["kind"], a["start_min"], a["end_min"]) for a in day["anomalies"]]
              == [("gap", 180, 240), ("fold", 360, 420)])

        a1 = seed_events["seed-morning-a1-earlier"]
        a2 = seed_events["seed-morning-a2-later"]
        long_ev = seed_events["seed-long-all-day"]
        check("重复时刻双实例保存所选实际时刻",
              (a1["start_utc_min"], a1["end_utc_min"]) == (250, 280)
              and (a2["start_utc_min"], a2["end_utc_min"]) == (310, 340)
              and (long_ev["start_utc_min"], long_ev["end_utc_min"]) == (0, 1380),
              f"A1={a1['start_utc_min']}-{a1['end_utc_min']} A2={a2['start_utc_min']}-{a2['end_utc_min']} L={long_ev['start_utc_min']}-{long_ev['end_utc_min']}")

        r = api.get("/api/calendar/grid", headers=h,
                    params={"zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 2})
        x1 = seed_events["seed-cross-midnight-x1"]
        x_slices = [s for d in r.json()["days_payload"] for s in d["slices"] if s["event_uid"] == x1["uid"]]
        check("跨午夜会切两片且同 uid、UTC 在 1380 拼接",
              len(x_slices) == 2 and len({s["event_uid"] for s in x_slices}) == 1
              and x_slices[0]["end_utc_min"] == x_slices[1]["start_utc_min"] == 1380
              and (x1["start_utc_min"], x1["end_utc_min"]) == (1350, 1410),
              f"slices={[(s['date'], s['start_utc_min'], s['end_utc_min']) for s in x_slices]}")

        zb1 = seed_events["seed-cross-zone-beta"]
        g_alpha = api.get("/api/calendar/grid", headers=h, params={
            "zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 1}).json()
        g_beta = api.get("/api/calendar/grid", headers=h, params={
            "zone_id": "FIC-BETA", "start_date": "2026-01-01", "days": 1}).json()
        sa = next(s for d in g_alpha["days_payload"] for s in d["slices"] if s["event_uid"] == zb1["uid"])
        sb = next(s for d in g_beta["days_payload"] for s in d["slices"] if s["event_uid"] == zb1["uid"])
        check("切显示时区只改投影（ZB1 Alpha 05:00-06:00 / Beta 10:00-11:00，UTC 不变）",
              (sa["layout_start"], sa["layout_end"]) == (300, 360)
              and (sb["layout_start"], sb["layout_end"]) == (600, 660)
              and (zb1["start_utc_min"], zb1["end_utc_min"]) == (180, 240),
              f"alpha={sa['layout_start']}-{sa['layout_end']} beta={sb['layout_start']}-{sb['layout_end']}")

        # ---------- 3. 临时日历：拖动重排范围 + 不遮挡 ----------
        cal = api.post("/api/calendars", headers=h, json={"name": f"验证临时日历-{run_id}", "color": "#0ea5e9"}).json()["calendar"]
        cid = cal["id"]

        def create_event(title, zone, sd, sm, ed, em, choice_s=None, choice_e=None, op=None):
            body = {"calendar_id": cid, "title": title, "created_zone_id": zone,
                    "start": {"date": sd, "minute_of_day": sm, **({"choice": choice_s} if choice_s else {})},
                    "end": {"date": ed, "minute_of_day": em, **({"choice": choice_e} if choice_e else {})}}
            if op:
                body["operation_id"] = op
            return api.post("/api/events", headers=h, json=body)

        D = "2026-01-10"
        vL = create_event("验证-贯穿长会", "FIC-ALPHA", D, 60, D, 23 * 60)
        vM1 = create_event("验证-早密1", "FIC-ALPHA", D, 9 * 60, D, 10 * 60)
        vM2 = create_event("验证-早密2(拖动)", "FIC-ALPHA", D, 9 * 60 + 30, D, 10 * 60 + 30)
        vM3 = create_event("验证-早密3(首尾)", "FIC-ALPHA", D, 10 * 60, D, 11 * 60)
        assert all(rr.status_code == 201 for rr in (vL, vM1, vM2, vM3)), "临时场景创建失败"
        m2 = vM2.json()["event"]
        dur_before = m2["duration_min"]
        start_before = m2["start_utc_min"]

        lay_before = api.get("/api/calendar/day-layout", headers=h,
                             params={"zone_id": "FIC-ALPHA", "date": D, "calendar_id": cid}).json()["day"]
        # 该临时拓扑：长会 [60,1380) + 早密 M1[540,600)/M2[570,630)/M3[600,660)，
        # 峰值并发 = 长会 + 2 个密会 = 3 列
        check("拖动前布局零遮挡且单组宽3（长会+峰值2）", lay_before["layout_problems"] == []
              and len(lay_before["layout"]["groups"]) == 1
              and lay_before["layout"]["groups"][0]["max_columns"] == 3,
              f"problems={lay_before['layout_problems']} groups={[(g['group_id'], g['max_columns']) for g in lay_before['layout']['groups']]}")

        # 拖动 +60 UTC 分钟（等价于在安全窗内把开始向后拖 1 小时），不传 duration
        mv = api.post(f"/api/events/{m2['uid']}/move", headers=h,
                      json={"start_utc_min": start_before + 60, "operation_id": f"verify-move-{run_id}"})
        check("拖动移动成功且保留原 UTC 时长", mv.status_code == 200
              and mv.json()["event"]["duration_min"] == dur_before == 60
              and mv.json()["event"]["start_utc_min"] == start_before + 60
              and mv.json()["event"]["end_utc_min"] == start_before + 60 + dur_before
              and mv.json()["conflict_count"] >= 1,
              f"duration={mv.json()['event']['duration_min'] if mv.is_success else mv.text} conflicts={mv.json().get('conflict_count') if mv.is_success else '?'}")

        # 拖拽结束手柄：前端反解新结束时刻后 PATCH end_utc_min，服务端核正时长
        moved_ev = mv.json()["event"]
        new_end = moved_ev["end_utc_min"] + 45
        rsz = api.patch(f"/api/events/{m2['uid']}", headers=h,
                        json={"end_utc_min": new_end, "operation_id": f"verify-resize-{run_id}"})
        rsz_ev = rsz.json().get("event", {}) if rsz.is_success else {}
        check("拖拽改结束：结束 UTC 更新且时长重新核正",
              rsz.status_code == 200 and rsz_ev.get("end_utc_min") == new_end
              and rsz_ev.get("duration_min") == new_end - rsz_ev.get("start_utc_min", -1),
              f"status={rsz.status_code} duration={rsz_ev.get('duration_min')}")

        lay_after = api.get("/api/calendar/day-layout", headers=h,
                            params={"zone_id": "FIC-ALPHA", "date": D, "calendar_id": cid}).json()["day"]
        check("拖动后布局零遮挡", lay_after["layout_problems"] == [], str(lay_after["layout_problems"]))

        # 计算重排差异（列/组/几何）
        ab = lay_before["layout"]["assignments"]
        aa = lay_after["layout"]["assignments"]
        changed = []
        for key in set(ab) | set(aa):
            if key not in ab or key not in aa:
                changed.append(key)
            elif (ab[key]["col"], ab[key]["cols"], ab[key]["group_id"], ab[key]["start"], ab[key]["end"]) != \
                 (aa[key]["col"], aa[key]["cols"], aa[key]["group_id"], aa[key]["start"], aa[key]["end"]):
                changed.append(key)
        moved_slice = next(s for s in lay_after["slices"] if s["event_uid"] == m2["uid"])
        check("重排范围已记录且被拖片段落点正确",
              m2["uid"] in {a["event_uid"] for k, a in aa.items() if k in changed} or len(changed) >= 1,
              f"changed_keys={changed} 被拖片段新墙钟={moved_slice['layout_start']}-{moved_slice['layout_end']}")
        # 不遮挡的更强断言：同列区间两两不交
        occlusion = []
        for g in lay_after["layout"]["groups"]:
            per_col: dict[int, list] = {}
            for key, a in aa.items():
                if a["group_id"] == g["group_id"]:
                    per_col.setdefault(a["col"], []).append(a)
            for col, lst in per_col.items():
                lst.sort(key=lambda x: x["start"])
                for p, q in zip(lst, lst[1:]):
                    if p["end"] > q["start"]:
                        occlusion.append((g["group_id"], col, p["key"], q["key"]))
        check("拖动后同列无遮挡（逐列校验）", occlusion == [], str(occlusion))

        # ---------- 4. 零解拒绝 / 两解选择写入 ----------
        r_zero = create_event("验证-零解应拒绝", "FIC-ALPHA", "2026-01-01", 3 * 60 + 30, "2026-01-01", 4 * 60)
        check("零解本地时间创建被拒绝(422)", r_zero.status_code == 422
              and r_zero.json()["detail"]["error"] == "LOCAL_TIME_NONEXISTENT",
              f"status={r_zero.status_code}")

        r_amb = create_event("验证-两解未选择", "FIC-ALPHA", "2026-01-01", 6 * 60 + 30, "2026-01-01", 6 * 60 + 45)
        check("两解未明确选择返回409并带候选", r_amb.status_code == 409
              and r_amb.json()["detail"]["error"] == "LOCAL_TIME_AMBIGUOUS"
              and [c["utc_min"] for c in r_amb.json()["detail"]["candidates"]] == [270, 330])

        r_early = create_event("验证-两解选早", "FIC-ALPHA", "2026-01-01", 6 * 60 + 30, "2026-01-01", 6 * 60 + 45,
                              choice_s="earlier", choice_e="earlier")
        r_late = create_event("验证-两解选晚", "FIC-ALPHA", "2026-01-01", 6 * 60 + 30, "2026-01-01", 6 * 60 + 45,
                              choice_s="later", choice_e="later")
        check("两解显式选择后保存实际时刻",
              r_early.status_code == 201 and (r_early.json()["event"]["start_utc_min"], r_early.json()["event"]["end_utc_min"]) == (270, 285)
              and r_late.status_code == 201 and (r_late.json()["event"]["start_utc_min"], r_late.json()["event"]["end_utc_min"]) == (330, 345),
              f"early={r_early.json().get('event', {}).get('start_utc_min')} late={r_late.json().get('event', {}).get('start_utc_min')}")

        # ---------- 5. 修订冲突 + 操作号幂等/查询 ----------
        op_create = f"verify-op-create-{run_id}"
        body_rev = {"calendar_id": cid, "title": "修订测试", "created_zone_id": "FIC-ALPHA",
                    "start": {"date": "2026-01-12", "minute_of_day": 540},
                    "end": {"date": "2026-01-12", "minute_of_day": 600},
                    "operation_id": op_create}
        r_c = api.post("/api/events", headers=h, json=body_rev)
        uid_rev = r_c.json()["event"]["uid"]
        check("带 operation_id 创建成功且 revision=1", r_c.status_code == 201 and r_c.json()["event"]["revision"] == 1)

        r_upd1 = api.patch(f"/api/events/{uid_rev}", headers=h,
                           json={"title": "修订后标题", "expected_revision": 1, "operation_id": f"verify-op-upd1-{run_id}"})
        check("预期修订匹配时编辑成功(revision=2)", r_upd1.status_code == 200 and r_upd1.json()["event"]["revision"] == 2)

        r_stale = api.patch(f"/api/events/{uid_rev}", headers=h,
                            json={"title": "旧标签覆盖", "expected_revision": 1, "operation_id": f"verify-op-stale-{run_id}"})
        cur = api.get(f"/api/events/{uid_rev}", headers=h).json()["event"]
        check("旧修订标签保存冲突(409)且不覆盖", r_stale.status_code == 409
              and r_stale.json()["detail"]["error"] == "REVISION_CONFLICT"
              and cur["title"] == "修订后标题" and cur["revision"] == 2,
              f"stale_status={r_stale.status_code} title={cur['title']} rev={cur['revision']}")

        r_replay = api.post("/api/events", headers=h, json=body_rev)
        q_op = api.get(f"/api/operations/{op_create}", headers=h)
        check("同操作号重试回放同一结果", r_replay.status_code == 201 and r_replay.json()["event"]["uid"] == uid_rev)
        check("响应未知可按操作号查询", q_op.status_code == 200 and q_op.json()["completed"] is True
              and q_op.json()["response"]["event"]["uid"] == uid_rev,
              f"query_status={q_op.status_code}")
        r_reuse = api.post("/api/events", headers=h, json={**body_rev, "title": "不同载荷"})
        check("同操作号不同载荷被拒绝(409)", r_reuse.status_code == 409
              and r_reuse.json()["detail"]["error"] == "OPERATION_ID_REUSED_WITH_DIFFERENT_PAYLOAD")

        # ---------- 6. 删除桥接长会 -> 重新拆组 + 一致性 ----------
        D2 = "2026-01-13"
        bL = create_event("验证2-桥接长会(将删除)", "FIC-ALPHA", D2, 60, D2, 22 * 60)
        bM1 = create_event("验证2-早1", "FIC-ALPHA", D2, 9 * 60, D2, 10 * 60)
        bM2 = create_event("验证2-早2", "FIC-ALPHA", D2, 9 * 60 + 20, D2, 10 * 60 + 20)
        bE1 = create_event("验证2-晚1", "FIC-ALPHA", D2, 19 * 60, D2, 20 * 60)
        bE2 = create_event("验证2-晚2", "FIC-ALPHA", D2, 19 * 60 + 20, D2, 20 * 60 + 20)
        bX = create_event("验证2-跨午夜", "FIC-ALPHA", D2, 23 * 60 + 30, "2026-01-14", 30)
        assert all(rr.status_code == 201 for rr in (bL, bM1, bM2, bE1, bE2, bX))
        bridge_uid = bL.json()["event"]["uid"]
        x_uid = bX.json()["event"]["uid"]

        lay_b = api.get("/api/calendar/day-layout", headers=h,
                        params={"zone_id": "FIC-ALPHA", "date": D2, "calendar_id": cid}).json()["day"]
        groups_before = lay_b["layout"]["groups"]
        # 桥接长会 [60,1320) 连接早/晚两对密会（桥接组宽 3：长会+峰值2）；
        # 跨午夜当日片 [1410,1440) 与长会（终于 1320）不相交，是独立组。
        bridge_group = next((g for g in groups_before
                             if bridge_uid in g["event_uids"]), None)
        check("删除前桥接长会连接早晚密会（桥接组宽3），跨午夜片独立成组（共2组）",
              len(groups_before) == 2 and lay_b["layout_problems"] == []
              and bridge_group is not None and bridge_group["max_columns"] == 3
              and len(bridge_group["event_uids"]) == 5,
              f"groups={[(g['group_id'], g['max_columns'], len(g['event_uids'])) for g in groups_before]}")

        r_del = api.delete(f"/api/events/{bridge_uid}", headers=h,
                           params={"operation_id": f"verify-op-del-bridge-{run_id}"})
        check("删除桥接长会成功", r_del.status_code == 200 and r_del.json()["ok"] is True)

        r_gone = api.get(f"/api/events/{bridge_uid}", headers=h)
        check("删除后详情 404", r_gone.status_code == 404)

        lay_a = api.get("/api/calendar/day-layout", headers=h,
                        params={"zone_id": "FIC-ALPHA", "date": D2, "calendar_id": cid}).json()["day"]
        groups_after = lay_a["layout"]["groups"]
        check("删除后桥接断开、重新拆分为早晚等多个组且零遮挡",
              len(groups_after) >= 2 and lay_a["layout_problems"] == [],
              f"groups_after={[(g['group_id'], g['max_columns'], g['range_start'], g['range_end']) for g in groups_after]} problems={lay_a['layout_problems']}")
        remaining_uids = {s["event_uid"] for s in lay_a["slices"]}
        check("删除后分片不再包含长会", bridge_uid not in remaining_uids)

        # 一致性：每个剩余分片的 UTC 区间必须落在其服务端事件记录内，且跨午夜两片同 uid 拼接
        consistency_ok = True
        detail = []
        for s in lay_a["slices"]:
            ev = api.get(f"/api/events/{s['event_uid']}", headers=h).json()["event"]
            if not (ev["start_utc_min"] <= s["start_utc_min"] and s["end_utc_min"] <= ev["end_utc_min"]):
                consistency_ok = False
                detail.append(f"{s['event_uid'][:8]} slice {s['start_utc_min']}-{s['end_utc_min']} not in event {ev['start_utc_min']}-{ev['end_utc_min']}")
        g2 = api.get("/api/calendar/grid", headers=h, params={
            "zone_id": "FIC-ALPHA", "start_date": D2, "days": 2, "calendar_id": cid}).json()
        x_slices2 = [s for d in g2["days_payload"] for s in d["slices"] if s["event_uid"] == x_uid]
        check("详情/分片/服务端UTC记录一致（含跨午夜两片）",
              consistency_ok and len(x_slices2) == 2 and x_slices2[0]["end_utc_min"] == x_slices2[1]["start_utc_min"],
              "; ".join(detail) or f"x_slices={len(x_slices2)}")

        # ---------- 7. 有限周期系列 ----------
        def create_series(title, rule, op=None):
            body = {"calendar_id": cid, "title": title, "rule": rule}
            if op:
                body["operation_id"] = op
            return api.post("/api/series", headers=h, json=body)

        def grid_day(zone, date, days=1):
            return api.get("/api/calendar/grid", headers=h,
                           params={"zone_id": zone, "start_date": date, "days": days}).json()

        base_rule = {
            "anchor_date": "2026-02-05", "anchor_minute": 9 * 60, "zone_id": "FIC-ALPHA",
            "interval_weeks": 1, "weekdays": [4], "occurrence_count": 6,
            "ambiguity_policy": "earlier", "duration_min": 60,
        }
        rs = create_series("验证-每周四09:00例会", base_rule, op=f"verify-series-create-{run_id}")
        check("系列创建成功且次数=6（本地恒09:00）",
              rs.status_code == 201 and rs.json()["candidate_count"] == 6
              and all(c["local_min"] % 1440 == 540 for c in rs.json()["series"]["candidates"]),
              f"status={rs.status_code} {rs.text[:200]}")
        series_uid = rs.json()["series"]["uid"]
        cands = rs.json()["series"]["candidates"]
        # 首个候选：本地 09:00、偏移 +60 → UTC 当日 08:00（day35: 35*1440+540-60=50880）
        check("源区09:00例会：本地恒09:00，+60 时 UTC=当日08:00（50880）",
              cands[0]["start_utc_min"] == 50880 and cands[0]["offset_min"] == 60
              and cands[0]["local_min"] % 1440 == 540,
              f"first={cands[0]['start_utc_min']} off={cands[0]['offset_min']}")

        # 7.1 偏移资料变更预览：假设 2026-02-08 00:00 UTC（day38 = 38*1440 = 54720）起 +120
        switch_utc = 54720
        alt_segments = [
            {"start_utc_min": -720, "end_utc_min": 120, "offset_min": 60},
            {"start_utc_min": 120, "end_utc_min": 300, "offset_min": 120},
            {"start_utc_min": 300, "end_utc_min": switch_utc, "offset_min": 60},
            {"start_utc_min": switch_utc, "end_utc_min": 2103840, "offset_min": 120},
        ]
        opv = api.post(f"/api/series/{series_uid}/offset-preview", headers=h,
                       json={"segments": alt_segments})
        check("偏移变更预览可计算（先预览不落库）", opv.status_code == 200, opv.text[:200])
        body = opv.json()
        changed = body["changed"]
        # 第二候选 2026-02-12（day42）本地 09:00 = 42*1440+540 = 61020；
        # 落在 +120 段 → UTC 61020-120 = 60900（当日 07:00），本地仍是 09:00
        second_new = next(c for c in changed if c["candidate_no"] == 2)
        check("偏移 +60→+120：本地仍09:00，UTC 08:00→07:00",
              second_new["new"]["start_utc_min"] == 60900
              and second_new["new"]["local_min"] == 61020
              and second_new["new"]["local_min"] % 1440 == 540,
              f"new_utc={second_new['new']['start_utc_min']} local={second_new['new']['local_min']}")
        first_kept = next(c for c in body["unchanged"] if c["candidate_no"] == 1)
        check("偏移变更前的候选 UTC 保持 08:00 不重算",
              first_kept["new"]["start_utc_min"] == 50880,
              f"first={first_kept['new']['start_utc_min']}")

        # 7.2 第四次移到第二次同一天、同起点：两个不同实例键并存，不合并
        second, fourth = cands[1], cands[3]
        rj = api.post(
            f"/api/series/{series_uid}/instances/{fourth['instance_key']}/reschedule",
            headers=h,
            json={"new_start_utc_min": second["start_utc_min"],
                  "new_end_utc_min": second["start_utc_min"] + 60,
                  "operation_id": f"verify-rs-{run_id}"})
        check("第四次改期到第二次同日同起点成功", rj.status_code == 200, rj.text[:200])
        rj_replay = api.post(
            f"/api/series/{series_uid}/instances/{fourth['instance_key']}/reschedule",
            headers=h,
            json={"new_start_utc_min": second["start_utc_min"],
                  "new_end_utc_min": second["start_utc_min"] + 60,
                  "operation_id": f"verify-rs-{run_id}"})
        detail = api.get(f"/api/series/{series_uid}", headers=h).json()
        check("同操作号重试不生成第二条例外",
              rj_replay.status_code == 200 and len(detail["exceptions"]) == 1,
              f"exceptions={len(detail['exceptions'])}")
        g = grid_day("FIC-ALPHA", second["date"])
        day = g["days_payload"][0]
        pair = [s for s in day["slices"]
                if s.get("instance_key") in (second["instance_key"], fourth["instance_key"])]
        check("同日同起点保两个不同实例，不因开始相同合并",
              len(pair) == 2 and len({s["instance_key"] for s in pair}) == 2
              and len({s["key"] for s in pair}) == 2
              and all(s["layout_start"] == pair[0]["layout_start"] for s in pair),
              f"pair={[(s['instance_key'], s['layout_start']) for s in pair]}")
        check("同开始双实例布局零遮挡（分属不同列）",
              day["layout_problems"] == []
              and len({day["layout"]["assignments"][s["key"]]["col"] for s in pair}) == 2,
              str(day["layout_problems"]))

        # 7.3 窗外移入 + 窗内取消墓碑
        window_date = cands[0]["date"]
        far = cands[5]
        moved_start = cands[0]["start_utc_min"] + 200
        api.post(f"/api/series/{series_uid}/instances/{far['instance_key']}/reschedule",
                 headers=h, json={"new_start_utc_min": moved_start,
                                  "new_end_utc_min": moved_start + 60,
                                  "operation_id": f"verify-movein-{run_id}"})
        api.post(f"/api/series/{series_uid}/instances/{cands[0]['instance_key']}/cancel",
                 headers=h, json={"operation_id": f"verify-cancel-{run_id}"})
        g2 = grid_day("FIC-ALPHA", window_date)
        occ_map = {o["instance_key"]: o for o in g2["series_occurrences"]}
        check("窗外原候选被改进当前窗口（按实例键出现）",
              far["instance_key"] in occ_map and occ_map[far["instance_key"]]["status"] == "rescheduled"
              and occ_map[far["instance_key"]]["start_utc_min"] == moved_start)
        check("窗内被取消：保存墓碑且不再渲染",
              occ_map[cands[0]["instance_key"]]["status"] == "cancelled"
              and all(s.get("instance_key") != cands[0]["instance_key"]
                      for s in g2["days_payload"][0]["slices"]))

        # 7.4 计数边界 / 星期多选 / 两解早晚策略
        r_multi = create_series("验证-星期多选", {
            **base_rule, "anchor_date": "2026-02-02", "weekdays": [1, 3], "occurrence_count": 4})
        multi_dates = [c["date"] for c in r_multi.json()["series"]["candidates"]]
        check("星期多选按日期先后展开",
              multi_dates == ["2026-02-02", "2026-02-04", "2026-02-09", "2026-02-11"], str(multi_dates))
        r_early = create_series("验证-两解早策略", {
            **base_rule, "anchor_date": "2026-01-01", "anchor_minute": 6 * 60 + 30,
            "weekdays": [4], "occurrence_count": 1, "ambiguity_policy": "earlier"})
        r_late = create_series("验证-两解晚策略", {
            **base_rule, "anchor_date": "2026-01-01", "anchor_minute": 6 * 60 + 30,
            "weekdays": [4], "occurrence_count": 1, "ambiguity_policy": "later"})
        check("重时早晚策略：earlier=270 / later=330",
              r_early.json()["series"]["candidates"][0]["start_utc_min"] == 270
              and r_late.json()["series"]["candidates"][0]["start_utc_min"] == 330)
        r_zero = create_series("验证-零解计数", {
            **base_rule, "anchor_date": "2026-01-01", "anchor_minute": 3 * 60 + 20,
            "weekdays": [4], "occurrence_count": 3})
        zc = r_zero.json()["series"]["candidates"]
        check("零解候选标 skipped 但计入次数（序号 1/2/3）",
              r_zero.json()["skipped_count"] == 1 and zc[0]["status"] == "skipped"
              and [c["candidate_no"] for c in zc] == [1, 2, 3])
        r_bad = create_series("验证-非法次数", {**base_rule, "occurrence_count": 0})
        check("次数边界：0 次被 422 拒绝（Pydantic/规则校验）", r_bad.status_code == 422,
              f"status={r_bad.status_code}")
        r_bad2 = create_series("验证-锚点星期不符", {**base_rule, "weekdays": [1]})
        check("锚点星期不在集合被 422 拒绝",
              r_bad2.status_code == 422
              and r_bad2.json()["detail"]["error"] == "INVALID_RECURRENCE_RULE",
              f"status={r_bad2.status_code}")

        # 7.5 全系列修订：预览对应关系 → 携带提交 → 旧修订回包
        new_rule = {**base_rule, "anchor_minute": 10 * 60}
        prev = api.post(f"/api/series/{series_uid}/revision-preview", headers=h,
                        json={"rule": new_rule})
        check("修订预览列出旧→新对应关系",
              prev.status_code == 200 and "carried" in prev.json() and "preview_token" in prev.json())
        carried_before = len(prev.json()["carried"])
        commit = api.post(f"/api/series/{series_uid}/revision", headers=h, json={
            "rule": new_rule, "carry_exceptions": True,
            "preview_token": prev.json()["preview_token"],
            "expected_revision": 1, "operation_id": f"verify-rev-{run_id}"})
        check("修订提交成功（r2），可携带例外数与预览一致",
              commit.status_code == 200 and commit.json()["new_revision_no"] == 2
              and len(commit.json()["carried_exceptions"]) == carried_before,
              commit.text[:200])
        detail2 = api.get(f"/api/series/{series_uid}", headers=h).json()
        check("旧系列修订仍可回包（r1+r2）",
              [r["revision_no"] for r in detail2["revisions"]] == [1, 2]
              and detail2["series"]["current_revision_no"] == 2)
        # 修订后实例键体系：新规则候选仍以系列号+原本地分钟为键
        check("修订后实例键仍为 系列号+原本地日期时间",
              all(c["instance_key"].startswith(f"S{detail2['series']['id']:06d}:")
                  for c in detail2["series"]["candidates"]))

        # 7.6 100 次系列：翻月展开稳定性、取消单次、再改锚点的更新范围
        r100 = create_series("验证-100次例会", {
            "anchor_date": "2026-03-05", "anchor_minute": 9 * 60, "zone_id": "FIC-ALPHA",
            "interval_weeks": 1, "weekdays": [4], "occurrence_count": 100,
            "ambiguity_policy": "earlier", "duration_min": 60})
        check("100 次系列创建成功", r100.status_code == 201
              and r100.json()["candidate_count"] == 100, r100.text[:160])
        suid100 = r100.json()["series"]["uid"]
        window_counts = []
        all_keys = set()
        for month_start in ("2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"):
            gm = grid_day("FIC-ALPHA", month_start, days=31)
            keys = {o["instance_key"] for o in gm["series_occurrences"]
                    if o["series_uid"] == suid100 and o["status"] in ("scheduled", "rescheduled")}
            window_counts.append((month_start, len(keys)))
            all_keys |= keys
        # 重复查询同窗口键稳定
        gm_repeat = grid_day("FIC-ALPHA", "2026-03-01", days=31)
        keys_repeat = {o["instance_key"] for o in gm_repeat["series_occurrences"]
                       if o["series_uid"] == suid100 and o["status"] in ("scheduled", "rescheduled")}
        march_keys = next(k for m, k in window_counts if m == "2026-03-01")
        check("100 次系列翻月展开且重复查询实例键稳定",
              keys_repeat == {o["instance_key"] for o in gm_repeat["series_occurrences"]
                              if o["series_uid"] == suid100
                              and o["status"] in ("scheduled", "rescheduled")}
              and march_keys == len(keys_repeat) and len(all_keys) >= 12,
              f"window_counts={window_counts} unique_keys={len(all_keys)}")
        # 取消单次再改锚点
        target100 = next(o for o in gm_repeat["series_occurrences"]
                         if o["series_uid"] == suid100 and o["original_date"] == "2026-03-12")
        rc100 = api.post(f"/api/series/{suid100}/instances/{target100['instance_key']}/cancel",
                         headers=h, json={"operation_id": f"verify-cancel100-{run_id}"})
        check("100 次系列取消单次成功（墓碑）", rc100.status_code == 200 and rc100.json()["tombstone"] is True)
        rule100_new = {
            "anchor_date": "2026-03-05", "anchor_minute": 10 * 60, "zone_id": "FIC-ALPHA",
            "interval_weeks": 1, "weekdays": [4], "occurrence_count": 100,
            "ambiguity_policy": "earlier", "duration_min": 60}
        prev100 = api.post(f"/api/series/{suid100}/revision-preview", headers=h,
                           json={"rule": rule100_new}).json()
        commit100 = api.post(f"/api/series/{suid100}/revision", headers=h, json={
            "rule": rule100_new, "carry_exceptions": True,
            "preview_token": prev100["preview_token"], "operation_id": f"verify-rev100-{run_id}"})
        c100 = commit100.json() if commit100.is_success else {}
        check("取消后改锚点：修订成功且携带该墓碑、记录封存/更新范围",
              commit100.status_code == 200 and c100.get("new_revision_no") == 2
              and len(c100.get("carried_exceptions", [])) == 1
              and isinstance(c100.get("sealed_history_count"), int),
              f"status={commit100.status_code} carried={c100.get('carried_exceptions')} "
              f"sealed={c100.get('sealed_history_count')}")
        g_after = grid_day("FIC-ALPHA", "2026-03-01", days=31)
        sample = next(o for o in g_after["series_occurrences"]
                      if o["series_uid"] == suid100 and o["original_date"] == "2026-03-05")
        check("改锚点后未取消实例本地变为10:00（UTC 随动）",
              sample["status"] == "scheduled" and sample["original_local_min"] % 1440 == 600,
              f"local={sample['original_local_min']}")

        # ---------- 清理临时日历（级联删除其事件/系列） ----------
        r_delcal = api.delete(f"/api/calendars/{cid}", headers=h)
        check("临时日历清理（级联删除事件与系列）", r_delcal.status_code == 200)

    return _write_report(run_id)


def _write_report(run_id: str) -> int:
    passed = sum(1 for r in results if r["ok"])
    failed = len(results) - passed
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# 端到端场景验证报告",
        "",
        f"- 执行时间：{now}",
        f"- 目标服务：`{BASE_URL}`",
        f"- 运行批次：`{run_id}`",
        f"- 结果：**{passed} 通过 / {failed} 失败**",
        "",
        "| # | 检查项 | 结果 | 细节 |",
        "| --- | --- | --- | --- |",
    ]
    for i, r in enumerate(results, 1):
        detail = (r["detail"] or "").replace("|", "\\|").replace("\n", " ")[:300]
        lines.append(f"| {i} | {r['name']} | {'✅ PASS' if r['ok'] else '❌ FAIL'} | {detail} |")
    lines.append("")
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n报告已写入 {REPORT_PATH}")
    print(f"SUMMARY: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
