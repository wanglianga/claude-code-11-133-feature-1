"""有限周期系列展开引擎（纯逻辑，权威实现）。

规则只包含五要素（外加固定 UTC 时长与歧义策略）：
  * 锚定本地日期时间 ``anchor_date + anchor_minute``（墙钟轴，不含时区换算）；
  * 源时区 ``zone_id``（虚构偏移表中的区）；
  * 每隔正整数周 ``interval_weeks``；
  * 指定星期集合 ``weekdays``（ISO 1..7）；
  * 正整数次数 ``occurrence_count``——次数按日期先后排列的**原始候选**计，
    包括被跳时跳过（零解）或已取消的候选。

候选反解语义
------------
每个候选的原本地日期时间通过**父任务（创建该系列时）的偏移表**反解：
  * 零解（跳变空缺）→ 标记 ``skipped``，不产生 UTC 区间，但仍占用一个候选序号；
  * 两解（回拨重复）→ 按系列显式 ``earlier`` / ``later`` 策略取解；
  * 唯一解直接采用。
持续时间是固定的 UTC 整数分钟数。

永久实例键
----------
``instance_key = "S<系列号>:<原本地分钟>"``，由系列号与原本地日期时间构成，
与反解出的 UTC 无关；一次改期只用该键覆盖新的 UTC 区间，**不能**把新日期
当作实例键。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from . import tzengine as tz

MINUTES_PER_DAY = tz.MINUTES_PER_DAY
MAX_OCCURRENCE_COUNT = 1000

AmbiguityPolicy = Literal["earlier", "later"]
CandidateStatus = Literal["scheduled", "skipped"]
ExceptionKind = Literal["reschedule", "cancel"]


class RecurrenceError(ValueError):
    """周期规则错误。"""


@dataclass(frozen=True)
class RecurrenceRule:
    """系列规则（一次系列修订的不可变快照）。"""

    anchor_date: str
    anchor_minute: int
    zone_id: str
    interval_weeks: int
    weekdays: tuple[int, ...]
    occurrence_count: int
    ambiguity_policy: AmbiguityPolicy
    duration_min: int

    def canonical(self) -> dict[str, Any]:
        return {
            "anchor_date": self.anchor_date,
            "anchor_minute": self.anchor_minute,
            "zone_id": self.zone_id,
            "interval_weeks": self.interval_weeks,
            "weekdays": list(self.weekdays),
            "occurrence_count": self.occurrence_count,
            "ambiguity_policy": self.ambiguity_policy,
            "duration_min": self.duration_min,
        }

    def to_dict(self) -> dict[str, Any]:
        d = self.canonical()
        d["weekdays"] = list(self.weekdays)
        return d


@dataclass(frozen=True)
class RawCandidate:
    """按日期先后排列的一个原始候选（零解也占位）。"""

    candidate_no: int  # 1-based 原始序号（含 skipped/cancelled）
    date_str: str
    local_min: int
    status: CandidateStatus
    start_utc_min: int | None
    end_utc_min: int | None
    offset_min: int | None
    chosen: str | None  # "earlier" / "later" / "unique" / None(skipped)

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_no": self.candidate_no,
            "date": self.date_str,
            "local_min": self.local_min,
            "local_label": tz.format_local_min(self.local_min),
            "status": self.status,
            "start_utc_min": self.start_utc_min,
            "end_utc_min": self.end_utc_min,
            "offset_min": self.offset_min,
            "chosen": self.chosen,
        }


@dataclass
class Occurrence:
    """窗口展开后的一个有效实例（可能被例外覆盖）。"""

    instance_key: str
    series_id: int
    revision_no: int
    candidate_no: int
    original_date: str
    original_local_min: int
    baseline_status: CandidateStatus
    status: str  # scheduled | skipped | rescheduled | cancelled
    start_utc_min: int | None
    end_utc_min: int | None
    duration_min: int | None
    frozen: bool
    exception_kind: ExceptionKind | None = None
    exception_id: int | None = None
    offset_min: int | None = None

    def is_renderable(self) -> bool:
        return self.status in ("scheduled", "rescheduled") and self.start_utc_min is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance_key": self.instance_key,
            "series_id": self.series_id,
            "revision_no": self.revision_no,
            "candidate_no": self.candidate_no,
            "original_date": self.original_date,
            "original_local_min": self.original_local_min,
            "baseline_status": self.baseline_status,
            "status": self.status,
            "start_utc_min": self.start_utc_min,
            "end_utc_min": self.end_utc_min,
            "duration_min": self.duration_min,
            "frozen": self.frozen,
            "exception_kind": self.exception_kind,
            "exception_id": self.exception_id,
            "offset_min": self.offset_min,
        }


# ---------------------------------------------------------------------------
# 规则校验
# ---------------------------------------------------------------------------

def validate_rule_payload(payload: dict[str, Any], table: dict[str, Any]) -> RecurrenceRule:
    """把 API 载荷校验并归一化为 RecurrenceRule；非法输入抛 RecurrenceError。"""
    try:
        anchor_date = date.fromisoformat(str(payload["anchor_date"])).isoformat()
    except (KeyError, TypeError, ValueError) as exc:
        raise RecurrenceError("anchor_date 必须是 YYYY-MM-DD") from exc

    anchor_minute = payload.get("anchor_minute")
    if not isinstance(anchor_minute, int) or isinstance(anchor_minute, bool) or not (0 <= anchor_minute < 1440):
        raise RecurrenceError("anchor_minute 必须是 [0,1440) 的整数")

    zone_id = payload.get("zone_id")
    if not isinstance(zone_id, str) or not zone_id:
        raise RecurrenceError("zone_id 必填")
    try:
        tz.get_zone(table, zone_id)
    except tz.UnknownZone as exc:
        raise RecurrenceError(str(exc)) from exc

    interval = payload.get("interval_weeks")
    if not isinstance(interval, int) or isinstance(interval, bool) or interval < 1:
        raise RecurrenceError("interval_weeks 必须是正整数")

    raw_days = payload.get("weekdays")
    if not isinstance(raw_days, list) or not raw_days:
        raise RecurrenceError("weekdays 必须是非空数组（ISO 星期 1..7）")
    weekdays = sorted({d for d in raw_days if isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7})
    if len(weekdays) != len(raw_days):
        raise RecurrenceError("weekdays 只允许 1..7 的整数且不应重复")

    count = payload.get("occurrence_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise RecurrenceError("occurrence_count 必须是正整数")
    if count > MAX_OCCURRENCE_COUNT:
        raise RecurrenceError(f"occurrence_count 上限 {MAX_OCCURRENCE_COUNT}（有限系列）")

    policy = payload.get("ambiguity_policy", "earlier")
    if policy not in ("earlier", "later"):
        raise RecurrenceError("ambiguity_policy 只支持 'earlier' / 'later'")

    duration = payload.get("duration_min")
    if not isinstance(duration, int) or isinstance(duration, bool) or duration < 1:
        raise RecurrenceError("duration_min 必须是正整数（固定 UTC 分钟数）")

    anchor_dow = date.fromisoformat(anchor_date).isoweekday()
    if anchor_dow not in weekdays:
        raise RecurrenceError(
            f"锚定日期 {anchor_date} 是 ISO 星期 {anchor_dow}，必须包含在 weekdays {weekdays} 内"
        )

    return RecurrenceRule(
        anchor_date=anchor_date,
        anchor_minute=anchor_minute,
        zone_id=zone_id,
        interval_weeks=interval,
        weekdays=tuple(weekdays),
        occurrence_count=count,
        ambiguity_policy=policy,  # type: ignore[arg-type]
        duration_min=duration,
    )


def zone_signature(zone: tz.Zone) -> str:
    """源时区偏移段签名：偏移资料变更后可据此发现缓存失效。"""
    raw = json.dumps(
        [{"s": g.start_utc_min, "e": g.end_utc_min, "o": g.offset_min} for g in zone.segments],
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def make_instance_key(series_id: int, local_min: int) -> str:
    """永久实例键：系列号 + 原本地日期时间（墙钟绝对分钟）。"""
    return f"S{int(series_id):06d}:{int(local_min)}"


# ---------------------------------------------------------------------------
# 候选生成
# ---------------------------------------------------------------------------

def _coverage_wall_bounds(zone: tz.Zone) -> tuple[int, int]:
    wall_lo = min(seg.start_utc_min + seg.offset_min for seg in zone.segments)
    wall_hi = max(seg.end_utc_min + seg.offset_min for seg in zone.segments)
    return wall_lo, wall_hi


def iter_candidates(
    rule: RecurrenceRule,
    table: dict[str, Any],
    *,
    zone_override: tz.Zone | None = None,
    stop_wall_min: int | None = None,
) -> list[RawCandidate]:
    """按日期先后展开全部（或到 stop_wall_min 为止）原始候选。

    候选序号在零解时照样递增——次数统计包含被跳时跳过的候选。
    """
    zone = zone_override or tz.get_zone(table, rule.zone_id)
    cover_lo, cover_hi = _coverage_wall_bounds(zone)
    anchor_di = tz.day_index(rule.anchor_date, table)
    anchor_dow = date.fromisoformat(rule.anchor_date).isoweekday()
    # 以锚点星期为 0 的周内偏移（0..6），排序后即周内日期先后
    in_week = sorted(((d - anchor_dow) % 7, d) for d in rule.weekdays)

    out: list[RawCandidate] = []
    week_index = 0
    while len(out) < rule.occurrence_count:
        week_base = anchor_di + week_index * rule.interval_weeks * 7
        for day_offset, _dow in in_week:
            if len(out) >= rule.occurrence_count:
                break
            cand_di = week_base + day_offset
            cand_date = tz.date_from_day_index(cand_di, table)
            local_min = cand_di * MINUTES_PER_DAY + rule.anchor_minute
            if stop_wall_min is not None and local_min > stop_wall_min:
                return out
            if local_min < cover_lo or local_min >= cover_hi:
                raise tz.OutOfCoverage(
                    f"系列候选墙钟 {tz.format_local_min(local_min)} 超出 {rule.zone_id} 偏移表覆盖范围"
                )
            solutions = tz.resolve_local(zone, local_min)
            no = len(out) + 1
            if not solutions:
                out.append(
                    RawCandidate(
                        candidate_no=no, date_str=cand_date, local_min=local_min,
                        status="skipped", start_utc_min=None, end_utc_min=None,
                        offset_min=None, chosen=None,
                    )
                )
                continue
            if len(solutions) == 1:
                picked, chosen_label = solutions[0], "unique"
            else:
                picked = solutions[0] if rule.ambiguity_policy == "earlier" else solutions[-1]
                chosen_label = rule.ambiguity_policy
            out.append(
                RawCandidate(
                    candidate_no=no, date_str=cand_date, local_min=local_min,
                    status="scheduled", start_utc_min=picked.utc_min,
                    end_utc_min=picked.utc_min + rule.duration_min,
                    offset_min=picked.offset_min, chosen=chosen_label,
                )
            )
        week_index += 1
    return out


def candidate_by_key(rule: RecurrenceRule, series_id: int, table: dict[str, Any],
                     instance_key: str) -> RawCandidate | None:
    for c in iter_candidates(rule, table):
        if make_instance_key(series_id, c.local_min) == instance_key:
            return c
    return None


# ---------------------------------------------------------------------------
# 窗口展开（动态路线：未冻结实例始终按当前偏移表现算）
# ---------------------------------------------------------------------------

def _intersects(start: int | None, end: int | None, lo: int, hi: int) -> bool:
    if start is None or end is None:
        return False
    return start < hi and end > lo


def expand_window(
    rule: RecurrenceRule,
    series_id: int,
    revision_no: int,
    table: dict[str, Any],
    utc_lo: int,
    utc_hi: int,
    *,
    frozen_rows: dict[str, dict[str, Any]] | None = None,
    exceptions: dict[str, dict[str, Any]] | None = None,
    stop_margin_min: int = MINUTES_PER_DAY,
) -> list[Occurrence]:
    """把一个系列修订展开到 UTC 查询窗口。

    frozen_rows: ``instance_key -> {start_utc_min,end_utc_min,status,frozen}``
                 已确认（例外/历史封存）实例，解释冻结，不随偏移表变化。
    exceptions:  ``instance_key -> {id, kind, new_start_utc_min, new_end_utc_min}``
    两路（动态/物化）都必须覆盖：窗外原候选被改进当前窗口、原在窗内被改出去。
    """
    frozen_rows = frozen_rows or {}
    exceptions = exceptions or {}
    zone = tz.get_zone(table, rule.zone_id)
    # 源区墙钟上的窗口包络（各段偏移不同，取包络）+ 一天余量容纳长会/跨日
    wall_hi = max(utc_hi + seg.offset_min for seg in zone.segments) + stop_margin_min

    occurrences: list[Occurrence] = []
    seen_keys: set[str] = set()
    for raw in iter_candidates(rule, table, stop_wall_min=wall_hi):
        key = make_instance_key(series_id, raw.local_min)
        seen_keys.add(key)
        frozen = key in frozen_rows
        exc = exceptions.get(key)

        if frozen:
            row = frozen_rows[key]
            base_start, base_end = row["start_utc_min"], row["end_utc_min"]
            base_status: CandidateStatus = row["status"] if row["status"] in ("scheduled", "skipped") else "scheduled"
        else:
            base_start, base_end = raw.start_utc_min, raw.end_utc_min
            base_status = raw.status

        eff_start, eff_end, status, exc_kind, exc_id = base_start, base_end, base_status, None, None
        if exc is not None:
            exc_kind = exc["kind"]
            exc_id = exc.get("id")
            if exc["kind"] == "cancel":
                eff_start, eff_end, status = None, None, "cancelled"
            else:
                eff_start, eff_end = exc["new_start_utc_min"], exc["new_end_utc_min"]
                status = "rescheduled"

        # 改期实例按生效区间判定窗口归属（原在窗内被改出去 → 本窗不再出现）；
        # 取消墓碑按原基线区间保留，使原槽位可见墓碑状态。
        if exc_kind == "reschedule":
            in_window = _intersects(eff_start, eff_end, utc_lo, utc_hi)
        else:
            in_window = _intersects(base_start, base_end, utc_lo, utc_hi)
        if not in_window:
            continue
        offset = None
        if eff_start is not None:
            try:
                offset = zone.offset_at(eff_start)
            except tz.OutOfCoverage:
                offset = raw.offset_min
        occurrences.append(
            Occurrence(
                instance_key=key, series_id=series_id, revision_no=revision_no,
                candidate_no=raw.candidate_no, original_date=raw.date_str,
                original_local_min=raw.local_min, baseline_status=base_status,
                status=status, start_utc_min=eff_start, end_utc_min=eff_end,
                duration_min=(eff_end - eff_start) if eff_start is not None and eff_end is not None else None,
                frozen=frozen, exception_kind=exc_kind, exception_id=exc_id, offset_min=offset,
            )
        )

    # 窗外原候选被例外改进当前窗口：候选本体不在墙钟窗口内，按例外区间补入
    registry = {make_instance_key(series_id, c.local_min): c for c in iter_candidates(rule, table)}
    for key, exc in exceptions.items():
        if key in seen_keys or exc["kind"] != "reschedule":
            continue
        raw = registry.get(key)
        if raw is None:
            continue
        eff_start, eff_end = exc["new_start_utc_min"], exc["new_end_utc_min"]
        if not _intersects(eff_start, eff_end, utc_lo, utc_hi):
            continue
        occurrences.append(
            Occurrence(
                instance_key=key, series_id=series_id, revision_no=revision_no,
                candidate_no=raw.candidate_no, original_date=raw.date_str,
                original_local_min=raw.local_min, baseline_status=raw.status,
                status="rescheduled", start_utc_min=eff_start, end_utc_min=eff_end,
                duration_min=eff_end - eff_start, frozen=True,
                exception_kind="reschedule", exception_id=exc.get("id"),
                offset_min=zone.offset_at(eff_start),
            )
        )
    occurrences.sort(key=lambda o: (o.start_utc_min if o.start_utc_min is not None else 10**18,
                                    o.original_local_min, o.instance_key))
    return occurrences


# ---------------------------------------------------------------------------
# 全系列修订预览：旧候选 → 新候选的显式对应关系
# ---------------------------------------------------------------------------

@dataclass
class RevisionPreview:
    old_rule: RecurrenceRule
    new_rule: RecurrenceRule
    cutover_utc_min: int
    carried: list[dict[str, Any]] = field(default_factory=list)
    unmatched_exceptions: list[dict[str, Any]] = field(default_factory=list)
    sealed_history: list[dict[str, Any]] = field(default_factory=list)
    new_candidates: list[dict[str, Any]] = field(default_factory=list)
    replaced_old_instances: list[dict[str, Any]] = field(default_factory=list)
    preview_token: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "old_rule": self.old_rule.to_dict(),
            "new_rule": self.new_rule.to_dict(),
            "cutover_utc_min": self.cutover_utc_min,
            "carried": self.carried,
            "unmatched_exceptions": self.unmatched_exceptions,
            "sealed_history": self.sealed_history,
            "new_candidates": self.new_candidates,
            "replaced_old_instances": self.replaced_old_instances,
            "preview_token": self.preview_token,
            "unmatched_count": len(self.unmatched_exceptions),
        }


def preview_revision(
    old_rule: RecurrenceRule,
    new_rule: RecurrenceRule,
    series_id: int,
    table: dict[str, Any],
    existing_exceptions: dict[str, dict[str, Any]],
) -> RevisionPreview:
    """列出旧修订 → 新修订的实例/例外对应关系。

    对应规则严格按**候选序号**（第 N 次 ↔ 第 N 次），不按当前排序拼接：
      * 新规则同序号候选存在且非 skipped → 例外可携带（改期区间/墓碑一并迁移）；
      * 新候选为零解 skipped 或新次数更短 → 无法对应，列入 unmatched 待人工处理；
      * 超过旧次数的新候选为纯新增。
    历史封存：旧修订中结束 UTC 早于新规则首个候选起点的实例原样保留。
    """
    old_cands = iter_candidates(old_rule, table)
    new_cands = iter_candidates(new_rule, table)
    new_by_no = {c.candidate_no: c for c in new_cands}
    old_by_key = {make_instance_key(series_id, c.local_min): c for c in old_cands}
    new_first_start = next((c.start_utc_min for c in new_cands if c.status == "scheduled"), None)
    if new_first_start is None:
        raise RecurrenceError("新规则没有任何可排期候选（全部零解），无法创建修订")
    cutover = new_first_start

    carried: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    sealed: list[dict[str, Any]] = []

    for key, exc in existing_exceptions.items():
        old_c = old_by_key.get(key)
        if old_c is None:
            unmatched.append({**_exc_view(key, exc), "reason": "old_instance_missing"})
            continue
        # 历史封存区内的例外随实例保留，不参与迁移
        if old_c.end_utc_min is not None and old_c.end_utc_min <= cutover:
            sealed.append({
                "instance_key": key, "candidate_no": old_c.candidate_no,
                "original_local_min": old_c.local_min, "date": old_c.date_str,
                "exception_kind": exc["kind"], "reason": "before_cutover_sealed",
            })
            continue
        nc = new_by_no.get(old_c.candidate_no)
        if nc is None:
            unmatched.append({**_exc_view(key, exc), "candidate_no": old_c.candidate_no,
                              "reason": "new_count_shorter"})
        elif nc.status == "skipped":
            unmatched.append({**_exc_view(key, exc), "candidate_no": old_c.candidate_no,
                              "new_instance_key": make_instance_key(series_id, nc.local_min),
                              "reason": "target_candidate_skipped"})
        else:
            carried.append({
                "candidate_no": old_c.candidate_no,
                "old_instance_key": key,
                "new_instance_key": make_instance_key(series_id, nc.local_min),
                "old_original_local_min": old_c.local_min,
                "new_original_local_min": nc.local_min,
                "old_date": old_c.date_str,
                "new_date": nc.date_str,
                "exception_kind": exc["kind"],
                "new_start_utc_min": exc["new_start_utc_min"] if exc["kind"] == "reschedule" else None,
                "new_end_utc_min": exc["new_end_utc_min"] if exc["kind"] == "reschedule" else None,
            })

    # 被截掉/跳过的普通旧实例（无例外）也列出，便于预览完整对应
    replaced: list[dict[str, Any]] = []
    for c in old_cands:
        if c.end_utc_min is not None and c.end_utc_min <= cutover:
            continue
        nc = new_by_no.get(c.candidate_no)
        if nc is None or nc.status == "skipped":
            replaced.append({
                "candidate_no": c.candidate_no, "old_instance_key": make_instance_key(series_id, c.local_min),
                "date": c.date_str, "reason": "new_count_shorter" if nc is None else "target_candidate_skipped",
            })

    preview = RevisionPreview(
        old_rule=old_rule,
        new_rule=new_rule,
        cutover_utc_min=cutover,
        carried=carried,
        unmatched_exceptions=unmatched,
        sealed_history=sealed,
        new_candidates=[c.to_dict() | {"instance_key": make_instance_key(series_id, c.local_min)} for c in new_cands],
        replaced_old_instances=replaced,
    )
    token_raw = json.dumps(
        {"new_rule": new_rule.canonical(), "cutover": cutover,
         "carried_keys": sorted(x["new_instance_key"] for x in carried),
         "unmatched": sorted(x["instance_key"] for x in unmatched)},
        sort_keys=True, ensure_ascii=False,
    )
    preview.preview_token = hashlib.sha256(token_raw.encode("utf-8")).hexdigest()
    return preview


def _exc_view(key: str, exc: dict[str, Any]) -> dict[str, Any]:
    return {
        "instance_key": key,
        "exception_kind": exc["kind"],
        "new_start_utc_min": exc.get("new_start_utc_min"),
        "new_end_utc_min": exc.get("new_end_utc_min"),
    }


# ---------------------------------------------------------------------------
# 偏移资料变更预览（历史已确认实例保持原 UTC 解释）
# ---------------------------------------------------------------------------

def preview_offset_change(
    rule: RecurrenceRule,
    series_id: int,
    table: dict[str, Any],
    alternate_zone: tz.Zone,
    *,
    from_local_min: int | None = None,
    frozen_keys: set[str] | None = None,
) -> dict[str, Any]:
    """用假设的新区段重新反解未确认实例；冻结实例（例外/历史封存）不变。"""
    frozen_keys = frozen_keys or set()
    current_zone = tz.get_zone(table, rule.zone_id)
    old_cands = iter_candidates(rule, table)
    new_cands = iter_candidates(rule, table, zone_override=alternate_zone)
    old_by_no = {c.candidate_no: c for c in old_cands}

    changed, unchanged, frozen_kept, skipped_new = [], [], [], []
    for nc in new_cands:
        key = make_instance_key(series_id, nc.local_min)
        oc = old_by_no.get(nc.candidate_no)
        view = {
            "candidate_no": nc.candidate_no,
            "date": nc.date_str,
            "local_min": nc.local_min,
            "local_label": tz.format_local_min(nc.local_min),
            "instance_key": key,
            "old": oc.to_dict() if oc else None,
            "new": nc.to_dict(),
        }
        if from_local_min is not None and nc.local_min < from_local_min:
            continue
        if key in frozen_keys or (oc is not None and make_instance_key(series_id, oc.local_min) in frozen_keys):
            view["kept_utc_min"] = oc.start_utc_min if oc else None
            frozen_kept.append(view)
        elif nc.status == "skipped" or (oc is not None and oc.status == "skipped" and nc.status == "skipped"):
            skipped_new.append(view)
        elif oc and oc.start_utc_min != nc.start_utc_min:
            changed.append(view)
        else:
            unchanged.append(view)

    return {
        "zone_id": rule.zone_id,
        "current_signature": zone_signature(current_zone),
        "alternate_signature": zone_signature(alternate_zone),
        "anchor_local_minute_rule": rule.to_dict(),
        "changed": changed,
        "unchanged": unchanged,
        "frozen_kept": frozen_kept,
        "skipped": skipped_new,
        "summary": {
            "changed": len(changed),
            "unchanged": len(unchanged),
            "frozen_kept": len(frozen_kept),
            "skipped": len(skipped_new),
        },
    }
