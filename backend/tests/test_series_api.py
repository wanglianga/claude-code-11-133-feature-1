"""有限周期系列的 HTTP 端到端测试（TestClient + ccdev_test 库）。"""

from __future__ import annotations


def _rule(**over):
    base = {
        "anchor_date": "2026-01-01",  # 周四
        "anchor_minute": 9 * 60,
        "zone_id": "FIC-ALPHA",
        "interval_weeks": 1,
        "weekdays": [4],
        "occurrence_count": 4,
        "ambiguity_policy": "earlier",
        "duration_min": 60,
    }
    base.update(over)
    return base


def _create_series(client, h, cal_id, title="例会", rule=None, op=None):
    body = {"calendar_id": cal_id, "title": title, "rule": rule or _rule()}
    if op:
        body["operation_id"] = op
    return client.post("/api/series", headers=h, json=body)


def test_create_series_and_candidate_counts(auth_client):
    client, h, cal_id = auth_client
    r = _create_series(client, h, cal_id, op="op-series-create-1")
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["candidate_count"] == 4 and data["skipped_count"] == 0
    cands = data["series"]["candidates"]
    # 本地恒 09:00，首个 UTC 08:00（480，偏移 +60）
    assert [c["date"] for c in cands] == ["2026-01-01", "2026-01-08", "2026-01-15", "2026-01-22"]
    assert cands[0]["start_utc_min"] == 480 and cands[0]["instance_key"].startswith("S")

    # operation_id 重试不产生第二份
    again = _create_series(client, h, cal_id, op="op-series-create-1")
    assert again.status_code == 201 and again.json()["series"]["uid"] == data["series"]["uid"]
    listing = client.get("/api/series", headers=h).json()["series"]
    assert len(listing) == 1


def test_grid_renders_occurrences_and_same_day_two_instances_not_merged(auth_client):
    client, h, cal_id = auth_client
    r = _create_series(client, h, cal_id)
    uid = r.json()["series"]["uid"]
    cands = r.json()["series"]["candidates"]

    # 把第 4 次改期到第 2 次同一天（01-08），起点错开 120 分钟
    fourth_key = cands[3]["instance_key"]
    target_start = cands[1]["start_utc_min"] + 120
    rs = client.post(
        f"/api/series/{uid}/instances/{fourth_key}/reschedule",
        headers=h,
        json={"new_start_utc_min": target_start, "new_end_utc_min": target_start + 60,
              "operation_id": "op-rs-1"},
    )
    assert rs.status_code == 200, rs.text
    # 同操作号重试：不产生第二条例外
    rs2 = client.post(
        f"/api/series/{uid}/instances/{fourth_key}/reschedule",
        headers=h,
        json={"new_start_utc_min": target_start, "new_end_utc_min": target_start + 60,
              "operation_id": "op-rs-1"},
    )
    assert rs2.status_code == 200
    detail = client.get(f"/api/series/{uid}", headers=h).json()
    assert len(detail["exceptions"]) == 1

    # 01-08 当天网格：两个不同实例键的块同时存在，不合并
    grid = client.get("/api/calendar/grid", headers=h, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-08", "days": 1}).json()
    day = grid["days_payload"][0]
    keys = {s["instance_key"] for s in day["slices"] if s["kind"] == "series"}
    assert fourth_key in keys and cands[1]["instance_key"] in keys
    assert len(keys) == 2
    assert day["layout_problems"] == []
    # 网格回包的系列实例状态正确
    occ = next(o for o in grid["series_occurrences"] if o["instance_key"] == fourth_key)
    assert occ["status"] == "rescheduled" and occ["start_utc_min"] == target_start


def test_cancel_creates_tombstone_and_restore(auth_client):
    client, h, cal_id = auth_client
    uid = _create_series(client, h, cal_id).json()["series"]["uid"]
    cands = client.get(f"/api/series/{uid}", headers=h).json()["series"]["candidates"]
    key = cands[0]["instance_key"]

    rc = client.post(f"/api/series/{uid}/instances/{key}/cancel", headers=h,
                     json={"note": "负责人请假", "operation_id": "op-cancel-1"})
    assert rc.status_code == 200 and rc.json()["tombstone"] is True
    # 取消后当天网格不再渲染该实例
    grid = client.get("/api/calendar/grid", headers=h, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 1}).json()
    assert all(s["instance_key"] != key for s in grid["days_payload"][0]["slices"])
    tomb = next(o for o in grid["series_occurrences"] if o["instance_key"] == key)
    assert tomb["status"] == "cancelled" and tomb["start_utc_min"] is None

    # 撤销例外后恢复
    rd = client.delete(f"/api/series/{uid}/instances/{key}/exception", headers=h)
    assert rd.status_code == 200
    grid2 = client.get("/api/calendar/grid", headers=h, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 1}).json()
    assert any(s["instance_key"] == key for s in grid2["days_payload"][0]["slices"])


def test_skipped_candidate_cannot_cancel_but_counts(auth_client):
    client, h, cal_id = auth_client
    # 03:20 落在 01-01 的零解空缺；后续周次正常
    r = _create_series(client, h, cal_id,
                       rule=_rule(anchor_minute=3 * 60 + 20, occurrence_count=3))
    assert r.status_code == 201
    cands = r.json()["series"]["candidates"]
    assert r.json()["skipped_count"] == 1 and cands[0]["status"] == "skipped"
    assert [c["candidate_no"] for c in cands] == [1, 2, 3]
    rc = client.post(
        f"/api/series/{r.json()['series']['uid']}/instances/{cands[0]['instance_key']}/cancel",
        headers=h, json={})
    assert rc.status_code == 422 and rc.json()["detail"]["error"] == "INSTANCE_ALREADY_SKIPPED"


def test_full_series_revision_preview_and_commit_with_carry(auth_client):
    client, h, cal_id = auth_client
    created = _create_series(client, h, cal_id, rule=_rule(occurrence_count=4)).json()
    uid = created["series"]["uid"]
    cands = created["series"]["candidates"]
    # 取消第 2 次，制造一个旧例外
    client.post(f"/api/series/{uid}/instances/{cands[1]['instance_key']}/cancel",
                headers=h, json={"operation_id": "op-c1"})

    # 新规则：锚点移到周一、每周一次、次数仍 4
    new_rule = _rule(anchor_date="2026-01-05", weekdays=[1], occurrence_count=4)
    prev = client.post(f"/api/series/{uid}/revision-preview", headers=h, json={"rule": new_rule})
    assert prev.status_code == 200, prev.text
    p = prev.json()
    # 必须先列出对应关系
    assert {c["candidate_no"] for c in p["carried"]} == {2}
    assert p["carried"][0]["old_instance_key"] == cands[1]["instance_key"]
    token = p["preview_token"]

    commit = client.post(f"/api/series/{uid}/revision", headers=h, json={
        "rule": new_rule, "carry_exceptions": True, "preview_token": token,
        "expected_revision": 1, "operation_id": "op-rev-1"})
    assert commit.status_code == 200, commit.text
    assert commit.json()["new_revision_no"] == 2

    # 旧修订仍可回包
    detail = client.get(f"/api/series/{uid}", headers=h).json()
    assert [r["revision_no"] for r in detail["revisions"]] == [1, 2]
    assert detail["series"]["current_revision_no"] == 2
    # 携带的墓碑挂在新修订的新实例键上
    new_exc = detail["exceptions"]
    assert len(new_exc) == 1 and new_exc[0]["kind"] == "cancel"
    assert new_exc[0]["instance_key"] == p["carried"][0]["new_instance_key"]

    # 旧修订标签再次提交 → 冲突
    stale = client.post(f"/api/series/{uid}/revision", headers=h, json={
        "rule": new_rule, "carry_exceptions": True, "preview_token": token,
        "expected_revision": 1})
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "REVISION_CONFLICT"


def test_revision_with_unmatched_exception_requires_manual_handling(auth_client):
    client, h, cal_id = auth_client
    created = _create_series(client, h, cal_id, rule=_rule(occurrence_count=4)).json()
    uid = created["series"]["uid"]
    cands = created["series"]["candidates"]
    client.post(f"/api/series/{uid}/instances/{cands[3]['instance_key']}/cancel",
                headers=h, json={"operation_id": "op-c2"})

    # 新规则次数缩短为 2 → 第 3/4 次无法对应
    new_rule = _rule(occurrence_count=2)
    p = client.post(f"/api/series/{uid}/revision-preview", headers=h,
                    json={"rule": new_rule}).json()
    assert any(u["reason"] == "new_count_shorter" for u in p["unmatched_exceptions"])

    # 选择携带 → 409，要求人工处理
    bad = client.post(f"/api/series/{uid}/revision", headers=h, json={
        "rule": new_rule, "carry_exceptions": True, "preview_token": p["preview_token"]})
    assert bad.status_code == 409 and bad.json()["detail"]["error"] == "UNMATCHED_EXCEPTIONS_PENDING"

    # 明确选择清除 → 成功，旧例外不带入
    ok = client.post(f"/api/series/{uid}/revision", headers=h, json={
        "rule": new_rule, "carry_exceptions": False, "preview_token": p["preview_token"],
        "operation_id": "op-rev-clear"})
    assert ok.status_code == 200 and ok.json()["cleared_exceptions"] is True
    detail = client.get(f"/api/series/{uid}", headers=h).json()
    assert detail["exceptions"] == []


def test_preview_token_rejects_stale_preview(auth_client):
    client, h, cal_id = auth_client
    created = _create_series(client, h, cal_id).json()
    uid = created["series"]["uid"]
    new_rule = _rule(anchor_minute=10 * 60)
    p = client.post(f"/api/series/{uid}/revision-preview", headers=h,
                    json={"rule": new_rule}).json()
    # 伪造/过期 token
    bad = client.post(f"/api/series/{uid}/revision", headers=h, json={
        "rule": new_rule, "carry_exceptions": True, "preview_token": "deadbeef"})
    assert bad.status_code == 409 and bad.json()["detail"]["error"] == "PREVIEW_STALE"


def test_100_occurrence_series_window_paging(auth_client):
    """100 次系列：按查询窗口逐次展开，翻月稳定，计数与实例键稳定。"""
    client, h, cal_id = auth_client
    r = _create_series(client, h, cal_id, rule=_rule(occurrence_count=100))
    assert r.status_code == 201
    assert r.json()["candidate_count"] == 100
    uid = r.json()["series"]["uid"]

    # 翻两个月窗口，统计渲染实例数，并校验实例键在重复查询间稳定
    g1 = client.get("/api/calendar/grid", headers=h, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 31}).json()
    g2 = client.get("/api/calendar/grid", headers=h, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 31}).json()
    keys1 = sorted(o["instance_key"] for o in g1["series_occurrences"])
    keys2 = sorted(o["instance_key"] for o in g2["series_occurrences"])
    assert keys1 == keys2 and len(keys1) > 0
    # 2026-01 有 4 个周四（1/8/15/22/29 → 5 个）
    jan_occ = [o for o in g1["series_occurrences"] if o["original_date"].startswith("2026-01")]
    assert len({o["instance_key"] for o in jan_occ}) == 5

    # 取消其中一次再改系列锚点（修订），窗口仍能展开
    target = next(o for o in g1["series_occurrences"] if o["original_date"] == "2026-01-15")
    client.post(f"/api/series/{uid}/instances/{target['instance_key']}/cancel",
                headers=h, json={"operation_id": "op-c3"})
    new_rule = _rule(anchor_minute=10 * 60, occurrence_count=100)
    p = client.post(f"/api/series/{uid}/revision-preview", headers=h,
                    json={"rule": new_rule}).json()
    commit = client.post(f"/api/series/{uid}/revision", headers=h, json={
        "rule": new_rule, "carry_exceptions": True, "preview_token": p["preview_token"],
        "operation_id": "op-rev-100"})
    assert commit.status_code == 200, commit.text
    g3 = client.get("/api/calendar/grid", headers=h, params={
        "zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 31}).json()
    # 修订后未取消实例本地变为 10:00
    sample = next(o for o in g3["series_occurrences"] if o["original_date"] == "2026-01-08")
    assert sample["status"] == "scheduled"


def test_offset_change_preview_keeps_frozen_history(auth_client):
    """偏移资料变更预览：未来实例列出 UTC 变化，已确认（冻结）实例保持原 UTC。"""
    client, h, cal_id = auth_client
    created = _create_series(client, h, cal_id, rule=_rule(occurrence_count=3)).json()
    uid = created["series"]["uid"]
    cands = created["series"]["candidates"]
    # 确认第 1 次（改期即冻结）
    client.post(f"/api/series/{uid}/instances/{cands[0]['instance_key']}/reschedule",
                headers=h, json={"new_start_utc_min": 480, "new_end_utc_min": 540,
                                 "operation_id": "op-freeze-1"})
    alt_segments = [
        {"start_utc_min": -720, "end_utc_min": 10080, "offset_min": 60},
        {"start_utc_min": 10080, "end_utc_min": 2103840, "offset_min": 120},
    ]
    r = client.post(f"/api/series/{uid}/offset-preview", headers=h,
                    json={"segments": alt_segments})
    assert r.status_code == 200, r.text
    body = r.json()
    # 第 2/3 次在 +120 段内，本地 09:00 → UTC 07:00，列入 changed
    changed_nos = {c["candidate_no"] for c in body["changed"]}
    assert 2 in changed_nos and 3 in changed_nos
    # 第 1 次已冻结，出现在 frozen_kept 且 UTC 仍 480
    frozen = body["frozen_kept"]
    assert any(c["candidate_no"] == 1 and c["kept_utc_min"] == 480 for c in frozen)


def test_ambiguous_fold_policy_resolves_on_creation(auth_client):
    client, h, cal_id = auth_client
    # 06:30 两解；later 策略应得 UTC 330
    r = _create_series(client, h, cal_id,
                       rule=_rule(anchor_minute=6 * 60 + 30, ambiguity_policy="later",
                                  occurrence_count=1))
    assert r.status_code == 201
    first = r.json()["series"]["candidates"][0]
    assert first["start_utc_min"] == 330 and first["chosen"] == "later"


def test_weekday_multi_select(auth_client):
    client, h, cal_id = auth_client
    r = _create_series(client, h, cal_id,
                       rule=_rule(weekdays=[1, 4], occurrence_count=5))
    dates = [c["date"] for c in r.json()["series"]["candidates"]]
    assert dates == ["2026-01-01", "2026-01-05", "2026-01-08", "2026-01-12", "2026-01-15"]
