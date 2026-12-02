"""有限周期系列领域服务：创建、例外（改期/墓碑）、修订预览与提交、窗口展开。

设计要点
--------
* 实例键永久化：``S<系列号>:<原本地分钟>``，改期只覆盖 UTC 区间，不拿新日期做键。
* 动态展开为主：未确认实例每次按当前偏移表反解；已确认（例外/历史封存）行
  存 ``recurrence_instances`` 冻结解释，偏移资料变更不重算。
* 全系列修订 = 新修订行 + 历史封存 + 例外按候选序号显式携带；无法对应的
  例外不自动拼接，返回预览由人工处理。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import recurrence as rec
from . import tzengine as tz
from .calendar_service import ApiError, get_owned_calendar
from .models import (
    Calendar,
    RecurrenceInstance,
    RecurrenceSeries,
    SeriesException,
    SeriesRevision,
    User,
)
from .schemas import SeriesCreate, InstanceCancel, InstanceReschedule, SeriesRevisionCreate


# ---------------------------------------------------------------------------
# 序列化与取数
# ---------------------------------------------------------------------------

def rule_from_revision(rev: SeriesRevision) -> rec.RecurrenceRule:
    return rec.RecurrenceRule(
        anchor_date=rev.anchor_date,
        anchor_minute=rev.anchor_minute,
        zone_id=rev.zone_id,
        interval_weeks=rev.interval_weeks,
        weekdays=tuple(int(x) for x in rev.weekdays.split(",") if x),
        occurrence_count=rev.occurrence_count,
        ambiguity_policy=rev.ambiguity_policy,  # type: ignore[arg-type]
        duration_min=rev.duration_min,
    )


def series_dict(s: RecurrenceSeries, current: SeriesRevision | None = None,
                candidate_summary: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": s.id,
        "uid": s.uid,
        "calendar_id": s.calendar_id,
        "title": s.title,
        "description": s.description or "",
        "current_revision_no": s.current_revision_no,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }
    if current is not None:
        out["current_rule"] = rule_from_revision(current).to_dict()
        out["zone_signature"] = current.zone_signature
        out["cutover_utc_min"] = current.cutover_utc_min
    if candidate_summary is not None:
        out["candidates"] = candidate_summary
    return out


def revision_dict(rev: SeriesRevision) -> dict[str, Any]:
    return {
        "revision_no": rev.revision_no,
        "is_current": rev.is_current,
        "rule": rule_from_revision(rev).to_dict(),
        "zone_signature": rev.zone_signature,
        "cutover_utc_min": rev.cutover_utc_min,
        "created_at": rev.created_at.isoformat() if rev.created_at else None,
    }


def exception_dict(exc: SeriesException) -> dict[str, Any]:
    return {
        "id": exc.id,
        "series_id": exc.series_id,
        "revision_no": exc.revision_no,
        "instance_key": exc.instance_key,
        "candidate_no": exc.candidate_no,
        "original_local_min": exc.original_local_min,
        "kind": exc.kind,
        "new_start_utc_min": exc.new_start_utc_min,
        "new_end_utc_min": exc.new_end_utc_min,
        "note": exc.note or "",
        "created_at": exc.created_at.isoformat() if exc.created_at else None,
    }


def get_owned_series(db: Session, user: User, uid: str) -> RecurrenceSeries:
    s = db.scalar(select(RecurrenceSeries).where(RecurrenceSeries.uid == uid))
    if s is None:
        raise ApiError(404, "SERIES_NOT_FOUND", f"周期系列 {uid} 不存在")
    cal = db.get(Calendar, s.calendar_id)
    if cal is None or cal.owner_id != user.id:
        raise ApiError(404, "SERIES_NOT_FOUND", f"周期系列 {uid} 不存在或不属于当前账号")
    return s


def current_revision(db: Session, series: RecurrenceSeries) -> SeriesRevision:
    rev = db.scalar(
        select(SeriesRevision)
        .where(SeriesRevision.series_id == series.id,
               SeriesRevision.revision_no == series.current_revision_no)
    )
    if rev is None:  # pragma: no cover - 数据完整性保护
        raise ApiError(500, "SERIES_REVISION_MISSING", "系列当前修订缺失，数据不一致")
    return rev


def check_series_revision(series: RecurrenceSeries, expected: int | None) -> None:
    if expected is not None and expected != series.current_revision_no:
        raise ApiError(
            409, "REVISION_CONFLICT",
            f"预期系列修订号 {expected} 与当前 {series.current_revision_no} 不一致，旧标签被拒绝",
            extra={"current_revision": series.current_revision_no},
        )


def _exceptions_map(db: Session, series_id: int, revision_no: int) -> dict[str, SeriesException]:
    rows = db.scalars(
        select(SeriesException).where(
            SeriesException.series_id == series_id,
            SeriesException.revision_no == revision_no,
        )
    ).all()
    return {r.instance_key: r for r in rows}


def _frozen_map(db: Session, series_id: int, revision_no: int) -> dict[str, RecurrenceInstance]:
    rows = db.scalars(
        select(RecurrenceInstance).where(
            RecurrenceInstance.series_id == series_id,
            RecurrenceInstance.revision_no == revision_no,
        )
    ).all()
    return {r.instance_key: r for r in rows}


# ---------------------------------------------------------------------------
# 创建系列
# ---------------------------------------------------------------------------

def create_series(db: Session, user: User, payload: SeriesCreate) -> dict[str, Any]:
    cal = get_owned_calendar(db, user, payload.calendar_id)
    table = tz.load_table()
    try:
        rule = rec.validate_rule_payload(payload.rule.model_dump(), table)
    except rec.RecurrenceError as exc:
        raise ApiError(422, "INVALID_RECURRENCE_RULE", str(exc)) from exc
    zone = tz.get_zone(table, rule.zone_id)

    series = RecurrenceSeries(
        calendar_id=cal.id,
        title=payload.title.strip(),
        description=payload.description or "",
        current_revision_no=1,
    )
    db.add(series)
    db.flush()  # 取得 series.id 以生成实例键
    rev = SeriesRevision(
        series_id=series.id, revision_no=1,
        anchor_date=rule.anchor_date, anchor_minute=rule.anchor_minute,
        zone_id=rule.zone_id, interval_weeks=rule.interval_weeks,
        weekdays=",".join(str(d) for d in rule.weekdays),
        occurrence_count=rule.occurrence_count, ambiguity_policy=rule.ambiguity_policy,
        duration_min=rule.duration_min, zone_signature=rec.zone_signature(zone),
        cutover_utc_min=None, is_current=True,
    )
    db.add(rev)
    db.commit()
    db.refresh(series)

    candidates = rec.iter_candidates(rule, table)
    summary = [
        c.to_dict() | {"instance_key": rec.make_instance_key(series.id, c.local_min)}
        for c in candidates
    ]
    skipped = sum(1 for c in candidates if c.status == "skipped")
    return {
        "series": series_dict(series, current_revision(db, series), summary),
        "candidate_count": len(candidates),
        "scheduled_count": len(candidates) - skipped,
        "skipped_count": skipped,
    }


def list_series(db: Session, user: User, calendar_id: int | None = None) -> dict[str, Any]:
    stmt = (
        select(RecurrenceSeries)
        .join(Calendar, RecurrenceSeries.calendar_id == Calendar.id)
        .where(Calendar.owner_id == user.id)
        .order_by(RecurrenceSeries.id)
    )
    if calendar_id is not None:
        get_owned_calendar(db, user, calendar_id)
        stmt = stmt.where(RecurrenceSeries.calendar_id == calendar_id)
    rows = db.scalars(stmt).all()
    return {"series": [series_dict(s, current_revision(db, s)) for s in rows]}


def get_series_detail(db: Session, user: User, uid: str, *, include_candidates: bool = True) -> dict[str, Any]:
    series = get_owned_series(db, user, uid)
    cur = current_revision(db, series)
    table = tz.load_table()
    rule = rule_from_revision(cur)
    summary = None
    if include_candidates:
        summary = [
            c.to_dict() | {"instance_key": rec.make_instance_key(series.id, c.local_min)}
            for c in rec.iter_candidates(rule, table)
        ]
    revs = db.scalars(
        select(SeriesRevision).where(SeriesRevision.series_id == series.id)
        .order_by(SeriesRevision.revision_no)
    ).all()
    excs = db.scalars(
        select(SeriesException).where(
            SeriesException.series_id == series.id,
            SeriesException.revision_no == series.current_revision_no,
        )
    ).all()
    frozen = db.scalars(
        select(RecurrenceInstance).where(
            RecurrenceInstance.series_id == series.id,
            RecurrenceInstance.revision_no == series.current_revision_no,
        )
    ).all()
    return {
        "series": series_dict(series, cur, summary),
        "revisions": [revision_dict(r) for r in revs],
        "exceptions": [exception_dict(e) for e in excs],
        "frozen_instances": [
            {
                "instance_key": f.instance_key,
                "candidate_no": f.candidate_no,
                "status": f.status,
                "start_utc_min": f.start_utc_min,
                "end_utc_min": f.end_utc_min,
                "frozen": f.frozen,
            }
            for f in frozen
        ],
    }


# ---------------------------------------------------------------------------
# 单次例外：改期 / 取消 / 撤销
# ---------------------------------------------------------------------------

def _load_instance_candidate(db: Session, series: RecurrenceSeries, rev: SeriesRevision,
                             instance_key: str) -> rec.RawCandidate:
    table = tz.load_table()
    rule = rule_from_revision(rev)
    cand = rec.candidate_by_key(rule, series.id, table, instance_key)
    if cand is None:
        raise ApiError(404, "INSTANCE_NOT_FOUND",
                       f"实例键 {instance_key} 不属于系列 {series.uid} 当前修订的原始候选")
    return cand


def _upsert_frozen(db: Session, series_id: int, revision_no: int, cand: rec.RawCandidate,
                   start_utc: int, end_utc: int, status: str) -> None:
    key = rec.make_instance_key(series_id, cand.local_min)
    row = next(
        (r for r in db.scalars(select(RecurrenceInstance).where(
            RecurrenceInstance.series_id == series_id,
            RecurrenceInstance.revision_no == revision_no,
            RecurrenceInstance.instance_key == key,
        )).all()),
        None,
    )
    if row is None:
        row = RecurrenceInstance(
            series_id=series_id, revision_no=revision_no,
            instance_key=key,
            candidate_no=cand.candidate_no, original_local_min=cand.local_min,
        )
        db.add(row)
    row.status = status
    row.start_utc_min = start_utc
    row.end_utc_min = end_utc
    row.offset_min = cand.offset_min
    row.frozen = True


def _upsert_exception(db: Session, series_id: int, revision_no: int, cand: rec.RawCandidate,
                      kind: str, start: int | None, end: int | None, note: str) -> SeriesException:
    key = rec.make_instance_key(series_id, cand.local_min)
    exc = next(
        (r for r in db.scalars(select(SeriesException).where(
            SeriesException.series_id == series_id,
            SeriesException.revision_no == revision_no,
            SeriesException.instance_key == key,
        )).all()),
        None,
    )
    if exc is None:
        exc = SeriesException(
            series_id=series_id, revision_no=revision_no, instance_key=key,
            candidate_no=cand.candidate_no, original_local_min=cand.local_min,
        )
        db.add(exc)
    # 幂等 upsert：同实例键永远只有一行例外，重试不会产生第二条例外
    exc.kind = kind
    exc.new_start_utc_min = start
    exc.new_end_utc_min = end
    exc.note = note or ""
    return exc


def reschedule_instance(db: Session, user: User, uid: str, instance_key: str,
                        payload: InstanceReschedule) -> dict[str, Any]:
    series = get_owned_series(db, user, uid)
    check_series_revision(series, payload.expected_revision)
    rev = current_revision(db, series)
    cand = _load_instance_candidate(db, series, rev, instance_key)
    if payload.new_end_utc_min <= payload.new_start_utc_min:
        raise ApiError(422, "END_NOT_AFTER_START", "改期后的 UTC 区间必须严格为正区间")
    table = tz.load_table()
    zone = tz.get_zone(table, rev.zone_id)
    try:
        zone.offset_at(payload.new_start_utc_min)
    except tz.OutOfCoverage as exc:
        raise ApiError(422, "OUT_OF_COVERAGE",
                       f"改期起点 UTC {payload.new_start_utc_min} 超出偏移表覆盖范围") from exc

    # 基线冻结行（保存原 UTC 解释，零解候选则以新区间落冻结行）
    base_start = cand.start_utc_min if cand.status == "scheduled" else payload.new_start_utc_min
    base_end = cand.end_utc_min if cand.status == "scheduled" else payload.new_end_utc_min
    _upsert_frozen(db, series.id, rev.revision_no, cand, base_start, base_end,
                   "scheduled" if cand.status == "scheduled" else "scheduled")
    exc = _upsert_exception(
        db, series.id, rev.revision_no, cand, "reschedule",
        payload.new_start_utc_min, payload.new_end_utc_min, payload.note,
    )
    db.commit()
    db.refresh(exc)
    conflicts = find_instance_conflicts(db, user, series.id, rev.revision_no,
                                        payload.new_start_utc_min, payload.new_end_utc_min,
                                        exclude_key=instance_key)
    return {
        "exception": exception_dict(exc),
        "series_revision_no": series.current_revision_no,
        "instance_key": instance_key,
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
    }


def cancel_instance(db: Session, user: User, uid: str, instance_key: str,
                    payload: InstanceCancel) -> dict[str, Any]:
    series = get_owned_series(db, user, uid)
    check_series_revision(series, payload.expected_revision)
    rev = current_revision(db, series)
    cand = _load_instance_candidate(db, series, rev, instance_key)
    if cand.status == "skipped":
        raise ApiError(422, "INSTANCE_ALREADY_SKIPPED",
                       "该候选原本就因跳时零解被跳过，没有可取消的实际会议；如需安排请使用改期")
    _upsert_frozen(db, series.id, rev.revision_no, cand, cand.start_utc_min, cand.end_utc_min, "scheduled")
    exc = _upsert_exception(db, series.id, rev.revision_no, cand, "cancel", None, None, payload.note)
    db.commit()
    db.refresh(exc)
    return {
        "exception": exception_dict(exc),
        "series_revision_no": series.current_revision_no,
        "instance_key": instance_key,
        "tombstone": True,
    }


def restore_instance(db: Session, user: User, uid: str, instance_key: str) -> dict[str, Any]:
    """撤销单次例外：删除墓碑/改期，实例回到系列规则解释（历史封存实例除外）。"""
    series = get_owned_series(db, user, uid)
    rev = current_revision(db, series)
    key = instance_key
    exc = db.scalar(
        select(SeriesException).where(
            SeriesException.series_id == series.id,
            SeriesException.revision_no == rev.revision_no,
            SeriesException.instance_key == key,
        )
    )
    if exc is None:
        raise ApiError(404, "EXCEPTION_NOT_FOUND", "该实例没有可撤销的单次例外")
    frozen = db.scalar(
        select(RecurrenceInstance).where(
            RecurrenceInstance.series_id == series.id,
            RecurrenceInstance.revision_no == rev.revision_no,
            RecurrenceInstance.instance_key == key,
        )
    )
    db.delete(exc)
    if frozen is not None and rev.cutover_utc_min is None:
        db.delete(frozen)
    db.commit()
    return {"ok": True, "instance_key": key, "series_revision_no": series.current_revision_no}


# ---------------------------------------------------------------------------
# 全系列修订：预览 + 确认提交
# ---------------------------------------------------------------------------

def preview_series_revision(db: Session, user: User, uid: str, rule_payload: dict[str, Any]) -> dict[str, Any]:
    series = get_owned_series(db, user, uid)
    rev = current_revision(db, series)
    table = tz.load_table()
    old_rule = rule_from_revision(rev)
    try:
        new_rule = rec.validate_rule_payload(rule_payload, table)
    except rec.RecurrenceError as exc:
        raise ApiError(422, "INVALID_RECURRENCE_RULE", str(exc)) from exc
    existing = {k: exception_dict(v) for k, v in _exceptions_map(db, series.id, rev.revision_no).items()}
    preview = rec.preview_revision(old_rule, new_rule, series.id, table, existing)
    out = preview.to_dict()
    out["series_uid"] = series.uid
    out["series_id"] = series.id
    out["current_revision_no"] = series.current_revision_no
    return out


def commit_series_revision(db: Session, user: User, uid: str, payload: SeriesRevisionCreate) -> dict[str, Any]:
    series = get_owned_series(db, user, uid)
    check_series_revision(series, payload.expected_revision)
    old_rev = current_revision(db, series)
    table = tz.load_table()
    old_rule = rule_from_revision(old_rev)
    try:
        new_rule = rec.validate_rule_payload(payload.rule.model_dump(), table)
    except rec.RecurrenceError as exc:
        raise ApiError(422, "INVALID_RECURRENCE_RULE", str(exc)) from exc

    existing_objs = _exceptions_map(db, series.id, old_rev.revision_no)
    existing = {k: exception_dict(v) for k, v in existing_objs.items()}
    preview = rec.preview_revision(old_rule, new_rule, series.id, table, existing)
    if preview.preview_token != payload.preview_token:
        raise ApiError(
            409, "PREVIEW_STALE",
            "预览令牌与当前数据计算结果不一致（规则或例外已变化），请重新预览后再确认",
        )
    if payload.carry_exceptions and preview.unmatched_exceptions:
        raise ApiError(
            409, "UNMATCHED_EXCEPTIONS_PENDING",
            "存在无法按候选序号对应的旧例外，必须先人工处理（撤销/改期），或明确选择清除全部旧例外",
            extra={"unmatched": preview.unmatched_exceptions},
        )

    new_no = old_rev.revision_no + 1
    zone = tz.get_zone(table, new_rule.zone_id)
    new_rev = SeriesRevision(
        series_id=series.id, revision_no=new_no,
        anchor_date=new_rule.anchor_date, anchor_minute=new_rule.anchor_minute,
        zone_id=new_rule.zone_id, interval_weeks=new_rule.interval_weeks,
        weekdays=",".join(str(d) for d in new_rule.weekdays),
        occurrence_count=new_rule.occurrence_count, ambiguity_policy=new_rule.ambiguity_policy,
        duration_min=new_rule.duration_min, zone_signature=rec.zone_signature(zone),
        cutover_utc_min=preview.cutover_utc_min, is_current=True,
    )
    old_rev.is_current = False
    db.add(new_rev)
    db.flush()

    old_cands = rec.iter_candidates(old_rule, table)
    new_cands = rec.iter_candidates(new_rule, table)
    new_by_no = {c.candidate_no: c for c in new_cands}
    old_frozen = _frozen_map(db, series.id, old_rev.revision_no)

    # 1) 历史封存：cutover 之前的旧实例（含其例外）原样复制到新修订，UTC 解释冻结
    sealed_keys: set[str] = set()
    for c in old_cands:
        if c.end_utc_min is None or c.end_utc_min > preview.cutover_utc_min:
            continue
        key = rec.make_instance_key(series.id, c.local_min)
        sealed_keys.add(key)
        src = old_frozen.get(key)
        db.add(RecurrenceInstance(
            series_id=series.id, revision_no=new_no, instance_key=key,
            candidate_no=c.candidate_no, original_local_min=c.local_min,
            status=src.status if src else c.status,
            start_utc_min=src.start_utc_min if src else c.start_utc_min,
            end_utc_min=src.end_utc_min if src else c.end_utc_min,
            offset_min=src.offset_min if src else c.offset_min, frozen=True,
        ))
        old_exc = existing_objs.get(key)
        if old_exc is not None:
            db.add(SeriesException(
                series_id=series.id, revision_no=new_no, instance_key=key,
                candidate_no=old_exc.candidate_no, original_local_min=old_exc.original_local_min,
                kind=old_exc.kind, new_start_utc_min=old_exc.new_start_utc_min,
                new_end_utc_min=old_exc.new_end_utc_min, note=old_exc.note,
            ))

    # 2) 携带例外：严格按预览的候选序号对应关系迁移到新实例键
    carried: list[dict[str, Any]] = []
    if payload.carry_exceptions:
        for item in preview.carried:
            old_exc = existing_objs[item["old_instance_key"]]
            nc = new_by_no[item["candidate_no"]]
            new_key = rec.make_instance_key(series.id, nc.local_min)
            db.add(SeriesException(
                series_id=series.id, revision_no=new_no, instance_key=new_key,
                candidate_no=nc.candidate_no, original_local_min=nc.local_min,
                kind=old_exc.kind,
                new_start_utc_min=old_exc.new_start_utc_min if old_exc.kind == "reschedule" else None,
                new_end_utc_min=old_exc.new_end_utc_min if old_exc.kind == "reschedule" else None,
                note=old_exc.note,
            ))
            if old_exc.kind == "reschedule":
                db.add(RecurrenceInstance(
                    series_id=series.id, revision_no=new_no, instance_key=new_key,
                    candidate_no=nc.candidate_no, original_local_min=nc.local_min,
                    status="scheduled", start_utc_min=old_exc.new_start_utc_min,
                    end_utc_min=old_exc.new_end_utc_min, offset_min=nc.offset_min, frozen=True,
                ))
            else:
                db.add(RecurrenceInstance(
                    series_id=series.id, revision_no=new_no, instance_key=new_key,
                    candidate_no=nc.candidate_no, original_local_min=nc.local_min,
                    status="scheduled", start_utc_min=nc.start_utc_min,
                    end_utc_min=nc.end_utc_min, offset_min=nc.offset_min, frozen=True,
                ))
            carried.append(item)

    series.current_revision_no = new_no
    db.commit()
    db.refresh(new_rev)
    return {
        "series": series_dict(series, new_rev),
        "new_revision_no": new_no,
        "cutover_utc_min": preview.cutover_utc_min,
        "sealed_history_count": len(sealed_keys),
        "carried_exceptions": carried,
        "cleared_exceptions": not payload.carry_exceptions,
        "unmatched_exceptions": preview.unmatched_exceptions,
        "preview_token": preview.preview_token,
    }


# ---------------------------------------------------------------------------
# 偏移资料变更预览（不落库）
# ---------------------------------------------------------------------------

def preview_offset_change(db: Session, user: User, uid: str, segments: list[dict[str, Any]],
                          from_local_min: int | None) -> dict[str, Any]:
    series = get_owned_series(db, user, uid)
    rev = current_revision(db, series)
    table = tz.load_table()
    rule = rule_from_revision(rev)
    try:
        alt_zone = tz.Zone(
            id=rule.zone_id, name=rule.zone_id, description="alternate preview",
            segments=tuple(tz.Segment(**s) for s in segments),
        )
    except TypeError as exc:
        raise ApiError(422, "INVALID_SEGMENTS", f"偏移段格式非法：{exc}") from exc
    # 连续性校验
    prev_end = None
    for s in alt_zone.segments:
        if s.end_utc_min <= s.start_utc_min:
            raise ApiError(422, "INVALID_SEGMENTS", "偏移段必须是左闭右开正区间")
        if prev_end is not None and s.start_utc_min != prev_end:
            raise ApiError(422, "INVALID_SEGMENTS", "偏移段不连续")
        prev_end = s.end_utc_min

    frozen_keys = {r.instance_key for r in _frozen_map(db, series.id, rev.revision_no).values()}
    frozen_keys |= set(_exceptions_map(db, series.id, rev.revision_no).keys())
    result = rec.preview_offset_change(
        rule, series.id, table, alt_zone,
        from_local_min=from_local_min, frozen_keys=frozen_keys,
    )
    result["series_uid"] = series.uid
    result["current_revision_no"] = series.current_revision_no
    return result


# ---------------------------------------------------------------------------
# 窗口展开（网格集成）
# ---------------------------------------------------------------------------

def collect_series_occurrences(db: Session, user: User, utc_lo: int, utc_hi: int,
                               calendar_id: int | None) -> list[dict[str, Any]]:
    """展开当前账号全部系列当前修订在 UTC 窗口内的有效实例（含窗外移入例外）。"""
    stmt = (
        select(RecurrenceSeries)
        .join(Calendar, RecurrenceSeries.calendar_id == Calendar.id)
        .where(Calendar.owner_id == user.id)
        .order_by(RecurrenceSeries.id)
    )
    if calendar_id is not None:
        stmt = stmt.where(RecurrenceSeries.calendar_id == calendar_id)
    series_rows = list(db.scalars(stmt).all())
    table = tz.load_table()
    out: list[dict[str, Any]] = []
    for s in series_rows:
        rev = current_revision(db, s)
        rule = rule_from_revision(rev)
        frozen = {
            k: {"start_utc_min": r.start_utc_min, "end_utc_min": r.end_utc_min,
                "status": r.status, "frozen": r.frozen}
            for k, r in _frozen_map(db, s.id, rev.revision_no).items()
        }
        excs = {
            k: {"id": v.id, "kind": v.kind,
                "new_start_utc_min": v.new_start_utc_min, "new_end_utc_min": v.new_end_utc_min}
            for k, v in _exceptions_map(db, s.id, rev.revision_no).items()
        }
        occs = rec.expand_window(
            rule, s.id, rev.revision_no, table, utc_lo, utc_hi,
            frozen_rows=frozen, exceptions=excs,
        )
        for o in occs:
            d = o.to_dict()
            d["series_uid"] = s.uid
            d["calendar_id"] = s.calendar_id
            d["title"] = s.title
            d["description"] = s.description or ""
            d["created_zone_id"] = rev.zone_id
            out.append(d)
    return out


def find_instance_conflicts(db: Session, user: User, series_id: int, revision_no: int,
                            start_utc: int, end_utc: int, exclude_key: str | None = None) -> list[dict[str, Any]]:
    """与窗口内其他系列实例 + 普通事件的 UTC 交叠（仅提示）。"""
    from .models import Event
    cal_ids = list(db.scalars(
        select(Calendar.id).where(Calendar.owner_id == user.id)).all())
    conflicts: list[dict[str, Any]] = []
    events = db.scalars(
        select(Event).where(Event.calendar_id.in_(cal_ids or [0]))
        .where(Event.end_utc_min > start_utc, Event.start_utc_min < end_utc)
    ).all()
    for e in events:
        conflicts.append({"kind": "event", "uid": e.uid, "title": e.title,
                          "start_utc_min": e.start_utc_min, "end_utc_min": e.end_utc_min})
    occs = collect_series_occurrences(db, user, start_utc, end_utc, None)
    for o in occs:
        if o["status"] not in ("scheduled", "rescheduled") or o["start_utc_min"] is None:
            continue
        if o["series_id"] == series_id and o["instance_key"] == exclude_key:
            continue
        if tz.intervals_overlap_utc(start_utc, end_utc, o["start_utc_min"], o["end_utc_min"]):
            conflicts.append({"kind": "series_instance", "instance_key": o["instance_key"],
                              "series_uid": o["series_uid"], "title": o["title"],
                              "start_utc_min": o["start_utc_min"], "end_utc_min": o["end_utc_min"]})
    return conflicts
