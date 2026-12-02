/**
 * 有限周期系列展开引擎（前端镜像，与 backend/app/recurrence.py 语义一致）。
 *
 * 规则五要素：锚定本地日期时间、源时区、每隔正整数周、星期集合、正整数次数。
 * 次数按日期先后的原始候选计，含零解跳过/取消的候选。实例键永久化：
 * `S<系列号>:<原本地分钟>`，与反解出的 UTC 无关。
 */

import {
  MINUTES_PER_DAY,
  dateFromDayIndex,
  dayIndex,
  formatLocalMin,
  getZone,
  resolveLocal,
  type Candidate,
  type OffsetTable,
  type OffsetZone,
} from './tz';

export const MAX_OCCURRENCE_COUNT = 1000;
export type AmbiguityPolicy = 'earlier' | 'later';
export type CandidateStatus = 'scheduled' | 'skipped';

export interface RecurrenceRule {
  anchor_date: string;
  anchor_minute: number;
  zone_id: string;
  interval_weeks: number;
  weekdays: number[];
  occurrence_count: number;
  ambiguity_policy: AmbiguityPolicy;
  duration_min: number;
}

export interface RawCandidate {
  candidate_no: number;
  date_str: string;
  local_min: number;
  status: CandidateStatus;
  start_utc_min: number | null;
  end_utc_min: number | null;
  offset_min: number | null;
  chosen: 'earlier' | 'later' | 'unique' | null;
}

export class RecurrenceRuleError extends Error {}

export function makeInstanceKey(seriesId: number, localMin: number): string {
  return `S${String(seriesId).padStart(6, '0')}:${localMin}`;
}

function isoWeekday(dateStr: string): number {
  const [y, m, d] = dateStr.split('-').map(Number);
  const dow = new Date(Date.UTC(y, m - 1, d)).getUTCDay(); // 0=周日
  return dow === 0 ? 7 : dow;
}

function coverageWallBounds(zone: OffsetZone): [number, number] {
  let lo = Infinity;
  let hi = -Infinity;
  for (const seg of zone.segments) {
    lo = Math.min(lo, seg.start_utc_min + seg.offset_min);
    hi = Math.max(hi, seg.end_utc_min + seg.offset_min);
  }
  return [lo, hi];
}

/** 校验并归一化规则；非法输入抛 RecurrenceRuleError。 */
export function validateRule(payload: Partial<RecurrenceRule>, table: OffsetTable): RecurrenceRule {
  const anchorDate = payload.anchor_date ?? '';
  if (!/^\d{4}-\d{2}-\d{2}$/.test(anchorDate) || Number.isNaN(Date.parse(`${anchorDate}T00:00:00Z`))) {
    throw new RecurrenceRuleError('anchor_date 必须是 YYYY-MM-DD');
  }
  const anchorMinute = payload.anchor_minute;
  if (!Number.isInteger(anchorMinute) || anchorMinute! < 0 || anchorMinute! >= 1440) {
    throw new RecurrenceRuleError('anchor_minute 必须是 [0,1440) 的整数');
  }
  const zoneId = payload.zone_id ?? '';
  if (!zoneId) throw new RecurrenceRuleError('zone_id 必填');
  getZone(table, zoneId); // 未知区抛 UnknownZoneError

  const interval = payload.interval_weeks;
  if (!Number.isInteger(interval) || interval! < 1) {
    throw new RecurrenceRuleError('interval_weeks 必须是正整数');
  }
  const rawDays = payload.weekdays ?? [];
  if (!Array.isArray(rawDays) || rawDays.length === 0) {
    throw new RecurrenceRuleError('weekdays 必须是非空数组（ISO 星期 1..7）');
  }
  if (rawDays.some((d) => !Number.isInteger(d) || d < 1 || d > 7)) {
    throw new RecurrenceRuleError('weekdays 只允许 1..7 的整数');
  }
  const weekdays = [...new Set(rawDays)].sort((a, b) => a - b);
  if (weekdays.length !== rawDays.length) throw new RecurrenceRuleError('weekdays 不应重复');

  const count = payload.occurrence_count;
  if (!Number.isInteger(count) || count! < 1) throw new RecurrenceRuleError('occurrence_count 必须是正整数');
  if (count! > MAX_OCCURRENCE_COUNT) throw new RecurrenceRuleError(`occurrence_count 上限 ${MAX_OCCURRENCE_COUNT}`);

  const policy = (payload.ambiguity_policy ?? 'earlier') as AmbiguityPolicy;
  if (policy !== 'earlier' && policy !== 'later') {
    throw new RecurrenceRuleError("ambiguity_policy 只支持 'earlier' / 'later'");
  }
  const duration = payload.duration_min;
  if (!Number.isInteger(duration) || duration! < 1) {
    throw new RecurrenceRuleError('duration_min 必须是正整数（固定 UTC 分钟数）');
  }
  const anchorDow = isoWeekday(anchorDate);
  if (!weekdays.includes(anchorDow)) {
    throw new RecurrenceRuleError(`锚定日期 ${anchorDate} 是 ISO 星期 ${anchorDow}，必须包含在 weekdays 内`);
  }
  return {
    anchor_date: anchorDate,
    anchor_minute: anchorMinute!,
    zone_id: zoneId,
    interval_weeks: interval!,
    weekdays,
    occurrence_count: count!,
    ambiguity_policy: policy,
    duration_min: duration!,
  };
}

interface FrozenRow {
  start_utc_min: number | null;
  end_utc_min: number | null;
  status: CandidateStatus;
  frozen: boolean;
}
interface ExceptionRow {
  id?: number;
  kind: 'reschedule' | 'cancel';
  new_start_utc_min: number | null;
  new_end_utc_min: number | null;
}

export interface Occurrence {
  instance_key: string;
  series_id: number;
  revision_no: number;
  candidate_no: number;
  original_date: string;
  original_local_min: number;
  baseline_status: CandidateStatus;
  status: 'scheduled' | 'skipped' | 'rescheduled' | 'cancelled';
  start_utc_min: number | null;
  end_utc_min: number | null;
  duration_min: number | null;
  frozen: boolean;
  exception_kind: 'reschedule' | 'cancel' | null;
  exception_id: number | null;
  offset_min: number | null;
}

function intersects(start: number | null, end: number | null, lo: number, hi: number): boolean {
  if (start === null || end === null) return false;
  return start < hi && end > lo;
}

/** 按日期先后展开原始候选（零解照样占位、序号照增）。 */
export function iterCandidates(
  rule: RecurrenceRule,
  table: OffsetTable,
  opts: { zoneOverride?: OffsetZone; stopWallMin?: number } = {},
): RawCandidate[] {
  const zone = opts.zoneOverride ?? getZone(table, rule.zone_id);
  const [coverLo, coverHi] = coverageWallBounds(zone);
  const anchorDi = dayIndex(rule.anchor_date, table);
  const anchorDow = isoWeekday(rule.anchor_date);
  const inWeek = rule.weekdays
    .map((d) => [(d - anchorDow + 7) % 7, d] as [number, number])
    .sort((a, b) => a[0] - b[0]);

  const out: RawCandidate[] = [];
  let weekIndex = 0;
  while (out.length < rule.occurrence_count) {
    const weekBase = anchorDi + weekIndex * rule.interval_weeks * 7;
    for (const [dayOffset] of inWeek) {
      if (out.length >= rule.occurrence_count) break;
      const candDi = weekBase + dayOffset;
      const candDate = dateFromDayIndex(candDi, table);
      const localMin = candDi * MINUTES_PER_DAY + rule.anchor_minute;
      if (opts.stopWallMin !== undefined && localMin > opts.stopWallMin) return out;
      if (localMin < coverLo || localMin >= coverHi) {
        throw new Error(`系列候选墙钟 ${formatLocalMin(localMin, table)} 超出 ${rule.zone_id} 覆盖范围`);
      }
      const solutions: Candidate[] = resolveLocal(zone, localMin, table);
      const no = out.length + 1;
      if (solutions.length === 0) {
        out.push({
          candidate_no: no, date_str: candDate, local_min: localMin, status: 'skipped',
          start_utc_min: null, end_utc_min: null, offset_min: null, chosen: null,
        });
        continue;
      }
      let picked: Candidate;
      let chosen: RawCandidate['chosen'];
      if (solutions.length === 1) {
        picked = solutions[0];
        chosen = 'unique';
      } else {
        picked = rule.ambiguity_policy === 'earlier' ? solutions[0] : solutions[solutions.length - 1];
        chosen = rule.ambiguity_policy;
      }
      out.push({
        candidate_no: no, date_str: candDate, local_min: localMin, status: 'scheduled',
        start_utc_min: picked.utc_min, end_utc_min: picked.utc_min + rule.duration_min,
        offset_min: picked.offset_min, chosen,
      });
    }
    weekIndex += 1;
  }
  return out;
}

/** 窗口展开（与后端 expand_window 同语义），供前端预览/测试使用。 */
export function expandWindow(
  rule: RecurrenceRule,
  seriesId: number,
  revisionNo: number,
  table: OffsetTable,
  utcLo: number,
  utcHi: number,
  frozenRows: Record<string, FrozenRow> = {},
  exceptions: Record<string, ExceptionRow> = {},
): Occurrence[] {
  const zone = getZone(table, rule.zone_id);
  const wallHi = Math.max(...zone.segments.map((s) => utcHi + s.offset_min)) + MINUTES_PER_DAY;
  const occurrences: Occurrence[] = [];
  const seen = new Set<string>();

  for (const raw of iterCandidates(rule, table, { stopWallMin: wallHi })) {
    const key = makeInstanceKey(seriesId, raw.local_min);
    seen.add(key);
    const frozenRow = frozenRows[key];
    const frozen = key in frozenRows;
    const exc = exceptions[key];

    let baseStart = raw.start_utc_min;
    let baseEnd = raw.end_utc_min;
    let baseStatus: CandidateStatus = raw.status;
    if (frozenRow) {
      baseStart = frozenRow.start_utc_min;
      baseEnd = frozenRow.end_utc_min;
      baseStatus = frozenRow.status;
    }

    let effStart = baseStart;
    let effEnd = baseEnd;
    let status: Occurrence['status'] = baseStatus;
    let excKind: Occurrence['exception_kind'] = null;
    let excId: number | null = null;
    if (exc) {
      excKind = exc.kind;
      excId = exc.id ?? null;
      if (exc.kind === 'cancel') {
        effStart = null;
        effEnd = null;
        status = 'cancelled';
      } else {
        effStart = exc.new_start_utc_min;
        effEnd = exc.new_end_utc_min;
        status = 'rescheduled';
      }
    }

    const inWindow =
      excKind === 'reschedule'
        ? intersects(effStart, effEnd, utcLo, utcHi)
        : intersects(baseStart, baseEnd, utcLo, utcHi);
    if (!inWindow) continue;

    occurrences.push({
      instance_key: key,
      series_id: seriesId,
      revision_no: revisionNo,
      candidate_no: raw.candidate_no,
      original_date: raw.date_str,
      original_local_min: raw.local_min,
      baseline_status: baseStatus,
      status,
      start_utc_min: effStart,
      end_utc_min: effEnd,
      duration_min: effStart !== null && effEnd !== null ? effEnd - effStart : null,
      frozen,
      exception_kind: excKind,
      exception_id: excId,
      offset_min: effStart !== null ? safeOffset(zone, effStart) : raw.offset_min,
    });
  }

  // 窗外原候选被例外改进当前窗口
  const registry = new Map(
    iterCandidates(rule, table).map((c) => [makeInstanceKey(seriesId, c.local_min), c]),
  );
  for (const [key, exc] of Object.entries(exceptions)) {
    if (seen.has(key) || exc.kind !== 'reschedule') continue;
    const raw = registry.get(key);
    if (!raw) continue;
    if (!intersects(exc.new_start_utc_min, exc.new_end_utc_min, utcLo, utcHi)) continue;
    occurrences.push({
      instance_key: key,
      series_id: seriesId,
      revision_no: revisionNo,
      candidate_no: raw.candidate_no,
      original_date: raw.date_str,
      original_local_min: raw.local_min,
      baseline_status: raw.status,
      status: 'rescheduled',
      start_utc_min: exc.new_start_utc_min,
      end_utc_min: exc.new_end_utc_min,
      duration_min: (exc.new_end_utc_min ?? 0) - (exc.new_start_utc_min ?? 0),
      frozen: true,
      exception_kind: 'reschedule',
      exception_id: exc.id ?? null,
      offset_min: safeOffset(zone, exc.new_start_utc_min!),
    });
  }
  return occurrences.sort(
    (a, b) =>
      (a.start_utc_min ?? 1e18) - (b.start_utc_min ?? 1e18) ||
      a.original_local_min - b.original_local_min ||
      a.instance_key.localeCompare(b.instance_key),
  );
}

function safeOffset(zone: OffsetZone, utcMin: number): number | null {
  for (const seg of zone.segments) {
    if (seg.start_utc_min <= utcMin && utcMin < seg.end_utc_min) return seg.offset_min;
  }
  return null;
}
