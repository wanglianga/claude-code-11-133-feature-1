import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import {
  expandWindow,
  iterCandidates,
  makeInstanceKey,
  validateRule,
  type RecurrenceRule,
} from './recurrence';
import type { OffsetTable, OffsetZone } from './tz';
import { getZone } from './tz';

const table = JSON.parse(
  readFileSync(resolve(process.cwd(), '../tz/offset_table.json'), 'utf-8'),
) as OffsetTable;

function rule(over: Partial<RecurrenceRule> = {}): RecurrenceRule {
  return {
    anchor_date: '2026-01-01', // 周四 ISO=4
    anchor_minute: 9 * 60,
    zone_id: 'FIC-ALPHA',
    interval_weeks: 1,
    weekdays: [4],
    occurrence_count: 4,
    ambiguity_policy: 'earlier',
    duration_min: 60,
    ...over,
  };
}

describe('周期候选生成（TS 镜像）', () => {
  it('每周 09:00 本地不漂移，UTC 08:00 起、周间隔 10080', () => {
    const cands = iterCandidates(rule(), table);
    expect(cands.map((c) => c.date_str)).toEqual([
      '2026-01-01', '2026-01-08', '2026-01-15', '2026-01-22',
    ]);
    expect(cands[0].start_utc_min).toBe(480);
    expect(cands.map((c) => c.start_utc_min)).toEqual([480, 480 + 10080, 480 + 20160, 480 + 30240]);
    expect(cands.every((c) => c.local_min % 1440 === 540)).toBe(true);
  });

  it('偏移 +60→+120：本地仍 09:00，UTC 08:00→07:00', () => {
    const alt: OffsetZone = {
      id: 'FIC-ALPHA', name: 'alt', description: '',
      segments: [
        { start_utc_min: -720, end_utc_min: 120, offset_min: 60 },
        { start_utc_min: 120, end_utc_min: 300, offset_min: 120 },
        { start_utc_min: 300, end_utc_min: 10080, offset_min: 60 },
        { start_utc_min: 10080, end_utc_min: 2103840, offset_min: 120 },
      ],
    };
    const cands = iterCandidates(rule({ occurrence_count: 2 }), table, { zoneOverride: alt });
    expect(cands[0].start_utc_min).toBe(480);
    expect(cands[1].offset_min).toBe(120);
    expect(cands[1].start_utc_min).toBe(10080 + 420); // 07:00 UTC
    expect(cands[1].local_min % 1440).toBe(540);
  });

  it('零解候选 skipped 但占序号；两解按 earlier/later 取 270/330', () => {
    const gap = iterCandidates(rule({ anchor_minute: 200, occurrence_count: 3 }), table);
    expect(gap[0].status).toBe('skipped');
    expect(gap.map((c) => c.candidate_no)).toEqual([1, 2, 3]);
    expect(gap.slice(1).every((c) => c.status === 'scheduled')).toBe(true);

    const early = iterCandidates(rule({ anchor_minute: 390, ambiguity_policy: 'earlier', occurrence_count: 1 }), table)[0];
    const late = iterCandidates(rule({ anchor_minute: 390, ambiguity_policy: 'later', occurrence_count: 1 }), table)[0];
    expect([early.start_utc_min, early.chosen]).toEqual([270, 'earlier']);
    expect([late.start_utc_min, late.chosen]).toEqual([330, 'later']);
  });

  it('星期多选按日期先后、隔周生效', () => {
    expect(iterCandidates(rule({ weekdays: [1, 4], occurrence_count: 5 }), table).map((c) => c.date_str)).toEqual([
      '2026-01-01', '2026-01-05', '2026-01-08', '2026-01-12', '2026-01-15',
    ]);
    expect(iterCandidates(rule({ interval_weeks: 2, occurrence_count: 3 }), table).map((c) => c.date_str)).toEqual([
      '2026-01-01', '2026-01-15', '2026-01-29',
    ]);
  });

  it('实例键永久且同日两个不同实例不合并', () => {
    const cands = iterCandidates(rule({ occurrence_count: 2 }), table);
    const k1 = makeInstanceKey(7, cands[0].local_min);
    const k2 = makeInstanceKey(7, cands[1].local_min);
    expect(k1).toBe('S000007:540');
    expect(k1).not.toBe(k2);
  });

  it('窗口展开：窗外移入出现、窗内取消留墓碑、改出窗外消失', () => {
    const r = rule({ occurrence_count: 6 });
    const cands = iterCandidates(r, table);
    const sid = 11;
    const keys = cands.map((c) => makeInstanceKey(sid, c.local_min));
    const target = cands[1];
    const lo = target.start_utc_min! - 30;
    const hi = target.end_utc_min! + 30;

    const farKey = makeInstanceKey(sid, cands[3].local_min);
    const movedIn = target.start_utc_min! + 5;
    const occ1 = expandWindow(r, sid, 1, table, lo, hi, {}, {
      [farKey]: { kind: 'reschedule', new_start_utc_min: movedIn, new_end_utc_min: movedIn + 60 },
    });
    const map1 = new Map(occ1.map((o) => [o.instance_key, o]));
    expect(map1.get(farKey)?.status).toBe('rescheduled');
    expect(map1.has(keys[1])).toBe(true);

    const occ2 = expandWindow(r, sid, 1, table, lo, hi, {}, {
      [keys[1]]: { kind: 'cancel', new_start_utc_min: null, new_end_utc_min: null },
    });
    const tomb = occ2.find((o) => o.instance_key === keys[1])!;
    expect(tomb.status).toBe('cancelled');
    expect(tomb.start_utc_min).toBeNull();

    const occ3 = expandWindow(r, sid, 1, table, lo, hi, {}, {
      [keys[1]]: { kind: 'reschedule', new_start_utc_min: hi + 500, new_end_utc_min: hi + 560 },
    });
    expect(occ3.some((o) => o.instance_key === keys[1])).toBe(false);
  });

  it('校验：锚点星期不在集合、零次数、未知时区均拒绝', () => {
    expect(() => validateRule(rule({ weekdays: [1] }), table)).toThrow();
    expect(() => validateRule(rule({ interval_weeks: 0 }), table)).toThrow();
    expect(() => validateRule(rule({ occurrence_count: 0 }), table)).toThrow();
    expect(() => validateRule(rule({ zone_id: 'NOPE' }), table)).toThrow();
  });

  it('getZone 覆盖检查（回归表结构）', () => {
    expect(getZone(table, 'FIC-ALPHA').segments).toHaveLength(3);
  });
});
