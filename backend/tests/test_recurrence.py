"""有限周期系列展开引擎的单元测试（不依赖 HTTP，直接驱动纯逻辑）。"""

from __future__ import annotations

import pytest

from app import recurrence as rec
from app import tzengine as tz


@pytest.fixture(scope="module")
def table():
    return tz.load_table()


def _rule(**over):
    base = dict(
        anchor_date="2026-01-01",  # 周四 ISO=4
        anchor_minute=9 * 60,
        zone_id="FIC-ALPHA",
        interval_weeks=1,
        weekdays=(4,),
        occurrence_count=4,
        ambiguity_policy="earlier",
        duration_min=60,
    )
    base.update(over)
    return rec.RecurrenceRule(**base)


def test_weekly_candidates_local_0900_utc_0800(table):
    """源区每周 09:00：本地恒 09:00，+60 时 UTC 08:00。"""
    rule = _rule()
    cands = rec.iter_candidates(rule, table)
    assert [c.candidate_no for c in cands] == [1, 2, 3, 4]
    assert [c.date_str for c in cands] == [
        "2026-01-01", "2026-01-08", "2026-01-15", "2026-01-22",
    ]
    # 本地都是 09:00
    assert all(tz.split_local_min(c.local_min)[1] == 540 for c in cands)
    # 首个候选 UTC 08:00（480），偏移 +60
    first = cands[0]
    assert (first.start_utc_min, first.offset_min, first.chosen) == (480, 60, "unique")
    assert first.end_utc_min == 540
    # 每周相隔 7*1440 墙钟分钟；UTC 同样相隔 10080
    assert [c.start_utc_min for c in cands] == [480, 480 + 10080, 480 + 20160, 480 + 30240]


def test_offset_change_plus60_to_plus120_utc_0800_to_0700_local_fixed(table):
    """偏移资料 +60→+120：本地仍 09:00，UTC 从 08:00 变 07:00。"""
    rule = _rule(occurrence_count=2)
    # 假设新区段：2026-01-08 00:00 UTC（=10080）起偏移改为 +120
    alt = tz.Zone(
        id="FIC-ALPHA", name="alt", description="",
        segments=(
            tz.Segment(-720, 120, 60),
            tz.Segment(120, 300, 120),
            tz.Segment(300, 10080, 60),
            tz.Segment(10080, 2103840, 120),
        ),
    )
    cands = rec.iter_candidates(rule, table, zone_override=alt)
    first, second = cands
    assert first.start_utc_min == 480                     # 01-01 仍 +60 → UTC 08:00
    assert second.offset_min == 120
    assert second.start_utc_min == 10620 - 120           # 本地 10620(01-08 09:00) → UTC 10500
    assert second.start_utc_min == 10080 + 7 * 60        # = 01-08 07:00 UTC
    # 本地钟面仍是 09:00
    assert tz.split_local_min(second.local_min)[1] == 540


def test_zero_solution_candidate_still_counts(table):
    """锚点落在跳时空缺：零解候选标 skipped，但序号照占、计数照算。"""
    rule = _rule(anchor_minute=3 * 60 + 20, occurrence_count=3)  # 03:20 ∈ [180,240)
    cands = rec.iter_candidates(rule, table)
    assert len(cands) == 3
    first = cands[0]
    assert first.status == "skipped" and first.start_utc_min is None
    assert [c.candidate_no for c in cands] == [1, 2, 3]
    # 后续周次已离开跳变日，恢复正常
    assert all(c.status == "scheduled" for c in cands[1:])


def test_ambiguous_fold_earlier_later_policy(table):
    """回拨重复窗口 06:30：两解按系列显式 earlier/later 取 270/330。"""
    early = _rule(anchor_minute=6 * 60 + 30, ambiguity_policy="earlier", occurrence_count=1)
    late = _rule(anchor_minute=6 * 60 + 30, ambiguity_policy="later", occurrence_count=1)
    ce = rec.iter_candidates(early, table)[0]
    cl = rec.iter_candidates(late, table)[0]
    assert (ce.start_utc_min, ce.chosen, ce.offset_min) == (270, "earlier", 120)
    assert (cl.start_utc_min, cl.chosen, cl.offset_min) == (330, "later", 60)


def test_weekday_multi_select_ordering(table):
    """星期多选 [周一,周四]：按日期先后排列，跨周继续。"""
    rule = _rule(weekdays=(1, 4), occurrence_count=5)
    cands = rec.iter_candidates(rule, table)
    assert [c.date_str for c in cands] == [
        "2026-01-01",  # 周四
        "2026-01-05",  # 周一
        "2026-01-08",  # 周四
        "2026-01-12",  # 周一
        "2026-01-15",  # 周四
    ]


def test_interval_two_weeks(table):
    rule = _rule(interval_weeks=2, occurrence_count=3)
    cands = rec.iter_candidates(rule, table)
    assert [c.date_str for c in cands] == ["2026-01-01", "2026-01-15", "2026-01-29"]


def test_instance_key_permanent_and_unique(table):
    """实例键 = 系列号 + 原本地分钟；两个不同实例即使 UTC 相同也不同键。"""
    rule = _rule(occurrence_count=2)
    cands = rec.iter_candidates(rule, table)
    k1 = rec.make_instance_key(7, cands[0].local_min)
    k2 = rec.make_instance_key(7, cands[1].local_min)
    assert k1 == "S000007:540" and k2 == "S000007:10620"
    assert k1 != k2


def test_expand_window_reschedule_moved_in_and_cancelled_out(table):
    """窗外原候选被改进窗口要出现；窗内被取消/改出要消失或变墓碑。"""
    rule = _rule(occurrence_count=6)
    cands = rec.iter_candidates(rule, table)
    series_id = 11
    keys = [rec.make_instance_key(series_id, c.local_min) for c in cands]

    # 窗口只覆盖第 2 次（01-08）附近
    target = cands[1]
    lo, hi = target.start_utc_min - 30, target.end_utc_min + 30

    # 1) 第 4 次（窗外）改期到该窗口内
    far = cands[3]
    far_key = rec.make_instance_key(series_id, far.local_min)
    moved_in_start = target.start_utc_min + 5
    exceptions = {far_key: {"id": 1, "kind": "reschedule",
                            "new_start_utc_min": moved_in_start,
                            "new_end_utc_min": moved_in_start + 60}}
    occs = rec.expand_window(rule, series_id, 1, table, lo, hi, exceptions=exceptions)
    got = {o.instance_key: o for o in occs}
    assert far_key in got and got[far_key].status == "rescheduled"
    assert got[far_key].start_utc_min == moved_in_start
    # 与第 2 次同窗、不同实例键，不会合并
    assert keys[1] in got and got[keys[1]].status == "scheduled"

    # 2) 第 2 次取消：窗口内只留墓碑（不可渲染）
    exceptions = {keys[1]: {"id": 2, "kind": "cancel",
                            "new_start_utc_min": None, "new_end_utc_min": None}}
    occs = rec.expand_window(rule, series_id, 1, table, lo, hi, exceptions=exceptions)
    got = {o.instance_key: o for o in occs}
    assert got[keys[1]].status == "cancelled" and got[keys[1]].start_utc_min is None
    assert all(o.is_renderable() for k, o in got.items() if k != keys[1])

    # 3) 第 2 次改期到窗口外：窗口内不再有可渲染的它
    exceptions = {keys[1]: {"id": 3, "kind": "reschedule",
                            "new_start_utc_min": hi + 500,
                            "new_end_utc_min": hi + 560}}
    occs = rec.expand_window(rule, series_id, 1, table, lo, hi, exceptions=exceptions)
    assert not any(o.instance_key == keys[1] and o.is_renderable() for o in occs)


def test_frozen_instance_keeps_utc_when_table_changes(table):
    """冻结实例在偏移资料变化后仍按原 UTC 解释。"""
    rule = _rule(occurrence_count=1)
    cands = rec.iter_candidates(rule, table)
    key = rec.make_instance_key(5, cands[0].local_min)
    frozen = {key: {"start_utc_min": 480, "end_utc_min": 540, "status": "scheduled", "frozen": True}}
    # 即使把窗口传得很宽，冻结行的 UTC 不被重新反解覆盖
    occs = rec.expand_window(rule, 5, 1, table, 0, 200000, frozen_rows=frozen)
    o = next(x for x in occs if x.instance_key == key)
    assert o.frozen is True and (o.start_utc_min, o.end_utc_min) == (480, 540)


def test_validation_rejects_bad_rules(table):
    with pytest.raises(rec.RecurrenceError):
        rec.validate_rule_payload({"anchor_date": "2026-01-01", "anchor_minute": 540,
                                   "zone_id": "FIC-ALPHA", "interval_weeks": 1,
                                   "weekdays": [1],  # 锚点是周四，不含星期4
                                   "occurrence_count": 3, "duration_min": 60}, table)
    with pytest.raises(rec.RecurrenceError):
        rec.validate_rule_payload({"anchor_date": "2026-01-01", "anchor_minute": 540,
                                   "zone_id": "FIC-ALPHA", "interval_weeks": 0,
                                   "weekdays": [4], "occurrence_count": 3, "duration_min": 60}, table)
    with pytest.raises(rec.RecurrenceError):
        rec.validate_rule_payload({"anchor_date": "2026-01-01", "anchor_minute": 540,
                                   "zone_id": "FIC-ALPHA", "interval_weeks": 1,
                                   "weekdays": [4], "occurrence_count": 0, "duration_min": 60}, table)
    with pytest.raises(rec.RecurrenceError):
        rec.validate_rule_payload({"anchor_date": "2026-01-01", "anchor_minute": 540,
                                   "zone_id": "NOPE", "interval_weeks": 1,
                                   "weekdays": [4], "occurrence_count": 3, "duration_min": 60}, table)


def test_revision_preview_matches_by_candidate_number_not_sort_order(table):
    """修订对应关系严格按候选序号；新次数变短/目标零解 → 无法对应，不按排序拼接。"""
    old = _rule(occurrence_count=4)
    # 新规则：次数缩短为 3，且把锚点改到周一（日期整体平移，序号仍对齐序号）
    new = _rule(anchor_date="2026-01-05", weekdays=(1,), occurrence_count=3)
    series_id = 9
    old_cands = rec.iter_candidates(old, table)
    exc_key = rec.make_instance_key(series_id, old_cands[3].local_min)  # 第 4 次的例外
    exceptions = {exc_key: {"id": 1, "kind": "cancel",
                            "new_start_utc_min": None, "new_end_utc_min": None}}
    preview = rec.preview_revision(old, new, series_id, table, exceptions)
    # 第 4 次在新规则里没有同序号候选 → unmatched，绝不拼给别的场次
    assert any(u["instance_key"] == exc_key and u["reason"] == "new_count_shorter"
               for u in preview.unmatched_exceptions)
    # 前 3 次序号对应（携带/普通替换列表里都能查到序号对齐）
    carried_nos = {c["candidate_no"] for c in preview.carried}
    assert 4 not in carried_nos
    assert preview.cutover_utc_min > 0
    # token 稳定可复算
    again = rec.preview_revision(old, new, series_id, table, exceptions)
    assert again.preview_token == preview.preview_token
