import { useMemo, useRef, useState } from 'react';
import {
  ApiClientError,
  api,
  newOperationId,
  type CalendarInfo,
  type OffsetTable,
} from '../api/client';
import { iterCandidates, validateRule, type RecurrenceRule } from '../core/recurrence';
import { formatLocalMin, getZone } from '../core/tz';
import { hhmmToMin, minToHHMM, todayStr } from '../utils/date';

const WEEK_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

interface Props {
  table: OffsetTable;
  defaultZoneId: string;
  calendars: CalendarInfo[];
  presetCalendarId: number | null;
  presetDate: string;
  onClose: () => void;
  onCreated: (info: { title: string; candidate_count: number; skipped_count: number }) => void;
  notify: (text: string, kind?: 'info' | 'success' | 'error') => void;
}

export default function SeriesCreateModal(p: Props) {
  const opIdRef = useRef(newOperationId());
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [calendarId, setCalendarId] = useState(p.presetCalendarId ?? p.calendars[0]?.id ?? 0);
  const [zoneId, setZoneId] = useState(p.defaultZoneId);
  const [anchorDate, setAnchorDate] = useState(p.presetDate || todayStr());
  const [anchorTime, setAnchorTime] = useState('09:00');
  const [intervalWeeks, setIntervalWeeks] = useState(1);
  const [weekdays, setWeekdays] = useState<number[]>([]);
  const [count, setCount] = useState(8);
  const [policy, setPolicy] = useState<'earlier' | 'later'>('earlier');
  const [duration, setDuration] = useState(60);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');

  const ruleAttempt: { rule: RecurrenceRule | null; error: string } = useMemo(() => {
    const anchorDow = new Date(`${anchorDate}T00:00:00Z`).getUTCDay();
    const isoDow = anchorDow === 0 ? 7 : anchorDow;
    const effectiveDays = weekdays.length > 0 ? weekdays : [isoDow];
    try {
      const rule = validateRule(
        {
          anchor_date: anchorDate,
          anchor_minute: hhmmToMin(anchorTime),
          zone_id: zoneId,
          interval_weeks: intervalWeeks,
          weekdays: effectiveDays,
          occurrence_count: count,
          ambiguity_policy: policy,
          duration_min: duration,
        },
        p.table,
      );
      return { rule, error: '' };
    } catch (e) {
      return { rule: null, error: (e as Error).message };
    }
  }, [anchorDate, anchorTime, zoneId, intervalWeeks, weekdays, count, policy, duration, p.table]);

  const preview = useMemo(() => {
    if (!ruleAttempt.rule) return null;
    try {
      return iterCandidates(ruleAttempt.rule, p.table);
    } catch {
      return null;
    }
  }, [ruleAttempt.rule, p.table]);

  function toggleWeekday(d: number) {
    setWeekdays((cur) => (cur.includes(d) ? cur.filter((x) => x !== d) : [...cur, d].sort((a, b) => a - b)));
  }

  async function submit() {
    if (!ruleAttempt.rule) {
      setFormError(ruleAttempt.error || '规则不合法');
      return;
    }
    if (title.trim().length === 0) {
      setFormError('请填写会议标题');
      return;
    }
    setBusy(true);
    setFormError('');
    try {
      const res = await api.createSeries({
        calendar_id: calendarId,
        title: title.trim(),
        description,
        rule: ruleAttempt.rule,
        operation_id: opIdRef.current,
      });
      p.onCreated({ title: res.series.title, candidate_count: res.candidate_count, skipped_count: res.skipped_count });
    } catch (e) {
      const ae = e as ApiClientError;
      setFormError(ae.message || '创建失败');
    } finally {
      setBusy(false);
    }
  }

  const zone = getZone(p.table, zoneId);
  const skipped = preview?.filter((c) => c.status === 'skipped').length ?? 0;

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && p.onClose()}>
      <div className="modal modal-wide" role="dialog" aria-modal="true">
        <div className="modal-head">
          <h3>新建周期系列（有限次数）</h3>
          <button className="modal-close" onClick={p.onClose} disabled={busy} aria-label="关闭">✕</button>
        </div>
        <div className="modal-body">
          {formError && <div className="conflict-banner">{formError}</div>}
          <div className="form-grid">
            <div className="field full">
              <label>系列标题</label>
              <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="例如：每周跨区例会" maxLength={200} autoFocus />
            </div>
            <div className="field">
              <label>所属日历</label>
              <select value={calendarId} onChange={(e) => setCalendarId(Number(e.target.value))}>
                {p.calendars.map((c) => (
                  <option key={c.id} value={c.id}>{c.name}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>源时区（锚定本地钟点）</label>
              <select value={zoneId} onChange={(e) => setZoneId(e.target.value)}>
                {p.table.zones.map((z) => (
                  <option key={z.id} value={z.id}>{z.id} · {z.name}</option>
                ))}
              </select>
            </div>

            <div className="field">
              <label>锚定本地日期</label>
              <input type="date" value={anchorDate} onChange={(e) => setAnchorDate(e.target.value)} />
            </div>
            <div className="field">
              <label>锚定当地钟点</label>
              <input type="time" step={60} value={anchorTime} onChange={(e) => setAnchorTime(e.target.value)} />
            </div>

            <div className="field">
              <label>每隔周数（正整数）</label>
              <input type="number" min={1} max={260} value={intervalWeeks}
                     onChange={(e) => setIntervalWeeks(Math.max(1, Number(e.target.value) || 1))} />
            </div>
            <div className="field">
              <label>次数（正整数，含跳过/取消候选）</label>
              <input type="number" min={1} max={1000} value={count}
                     onChange={(e) => setCount(Math.max(1, Number(e.target.value) || 1))} />
            </div>

            <div className="field">
              <label>固定 UTC 持续（分钟）</label>
              <input type="number" min={1} max={1440} value={duration}
                     onChange={(e) => setDuration(Math.max(1, Number(e.target.value) || 1))} />
            </div>
            <div className="field">
              <label>回拨两解策略</label>
              <select value={policy} onChange={(e) => setPolicy(e.target.value as 'earlier' | 'later')}>
                <option value="earlier">早一次（UTC 较小）</option>
                <option value="later">晚一次（UTC 较大）</option>
              </select>
            </div>

            <div className="field full">
              <label>星期集合（不选则默认锚点所在星期）</label>
              <div className="weekday-chips">
                {WEEK_LABELS.map((label, i) => {
                  const dow = i + 1;
                  const active = weekdays.includes(dow);
                  return (
                    <button type="button" key={dow}
                            className={`weekday-chip ${active ? 'active' : ''}`}
                            onClick={() => toggleWeekday(dow)}>
                      {label}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="field full">
              <label>描述 / 备注</label>
              <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={10000} />
            </div>

            <div className="field full">
              <div className="resolve-note ok">
                本地钟点锚定在 <b>{zone.id}</b>：偏移变化时本地仍是 {minToHHMM(hhmmToMin(anchorTime))}，
                UTC 自动调整；零解候选标记跳过但仍计次数，两解按「{policy === 'earlier' ? '早一次' : '晚一次'}」处理。
              </div>
            </div>

            {ruleAttempt.error && (
              <div className="field full">
                <div className="resolve-note err">规则校验：{ruleAttempt.error}</div>
              </div>
            )}

            {preview && preview.length > 0 && (
              <div className="field full">
                <div className="candidate-preview">
                  <div className="cp-head">
                    候选预览：共 <b>{preview.length}</b> 次
                    （可排期 {preview.length - skipped} · 零解跳过 {skipped}）
                  </div>
                  <div className="cp-list">
                    {preview.slice(0, 12).map((c) => (
                      <span key={`${c.candidate_no}-${c.local_min}`} className={`cp-item ${c.status === 'skipped' ? 'skip' : ''}`}>
                        #{c.candidate_no} {formatLocalMin(c.local_min, p.table)}
                        {c.status === 'skipped' ? '（跳过）' : c.chosen === 'earlier' || c.chosen === 'later' ? `（${c.chosen === 'earlier' ? '早' : '晚'}）` : ''}
                      </span>
                    ))}
                    {preview.length > 12 && <span className="cp-item">… 另 {preview.length - 12} 次</span>}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
        <div className="modal-foot">
          <button className="btn ghost" onClick={p.onClose} disabled={busy}>取消</button>
          <button className="btn" onClick={submit} disabled={busy || !ruleAttempt.rule}>
            {busy ? '提交中…' : '创建周期系列'}
          </button>
        </div>
      </div>
    </div>
  );
}
