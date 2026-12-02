import { useMemo, useRef, useState } from 'react';
import {
  ApiClientError,
  api,
  newOperationId,
  type CalendarInfo,
  type OffsetTable,
  type RevisionPreview,
  type SeriesInfo,
} from '../api/client';
import { validateRule, type RecurrenceRule } from '../core/recurrence';
import { minToHHMM } from '../utils/date';

const WEEK_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

interface Props {
  table: OffsetTable;
  calendars: CalendarInfo[];
  series: SeriesInfo;
  onClose: () => void;
  onCommitted: (newRevisionNo: number) => void;
  notify: (text: string, kind?: 'info' | 'success' | 'error') => void;
}

function ruleFromSeries(s: SeriesInfo): RecurrenceRule {
  const r = s.current_rule!;
  return { ...r, weekdays: [...r.weekdays] };
}

export default function SeriesEditModal(p: Props) {
  const base = ruleFromSeries(p.series);
  const opIdRef = useRef(newOperationId());
  const [title] = useState(p.series.title);
  const [anchorDate, setAnchorDate] = useState(base.anchor_date);
  const [anchorTime, setAnchorTime] = useState(minToHHMM(base.anchor_minute));
  const [intervalWeeks, setIntervalWeeks] = useState(base.interval_weeks);
  const [weekdays, setWeekdays] = useState<number[]>(base.weekdays);
  const [count, setCount] = useState(base.occurrence_count);
  const [policy, setPolicy] = useState<'earlier' | 'later'>(base.ambiguity_policy);
  const [duration, setDuration] = useState(base.duration_min);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [preview, setPreview] = useState<RevisionPreview | null>(null);

  const ruleAttempt = useMemo(() => {
    try {
      const rule = validateRule(
        {
          anchor_date: anchorDate,
          anchor_minute: Math.floor(
            Number(anchorTime.slice(0, 2)) * 60 + Number(anchorTime.slice(3, 5)),
          ),
          zone_id: base.zone_id,
          interval_weeks: intervalWeeks,
          weekdays,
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
  }, [anchorDate, anchorTime, base.zone_id, intervalWeeks, weekdays, count, policy, duration, p.table]);

  function toggleWeekday(d: number) {
    setPreview(null);
    setWeekdays((cur) => (cur.includes(d) ? cur.filter((x) => x !== d) : [...cur, d].sort((a, b) => a - b)));
  }

  async function fetchPreview() {
    if (!ruleAttempt.rule) {
      setFormError(ruleAttempt.error);
      return;
    }
    setBusy(true);
    setFormError('');
    try {
      const pv = await api.revisionPreview(p.series.uid, ruleAttempt.rule);
      setPreview(pv);
    } catch (e) {
      setFormError((e as ApiClientError).message || '预览失败');
    } finally {
      setBusy(false);
    }
  }

  async function commit(carry: boolean) {
    if (!preview || !ruleAttempt.rule) return;
    if (carry && preview.unmatched_count > 0) {
      setFormError('存在无法对应的例外：请先在日历上人工处理，或改为「清除全部旧例外」。');
      return;
    }
    setBusy(true);
    try {
      const res = await api.commitRevision(p.series.uid, {
        rule: ruleAttempt.rule,
        carry_exceptions: carry,
        preview_token: preview.preview_token,
        expected_revision: p.series.current_revision_no,
        operation_id: opIdRef.current,
      });
      p.notify(
        `系列修订 r${res.new_revision_no as number} 已创建：封存历史 ${res.sealed_history_count as number} 处，` +
          `${carry ? `携带例外 ${(res.carried_exceptions as unknown[]).length} 处` : '旧例外已全部清除'}`,
        'success',
      );
      p.onCommitted(res.new_revision_no as number);
    } catch (e) {
      const ae = e as ApiClientError;
      if (ae.status === 409 && ae.errorCode === 'PREVIEW_STALE') {
        setFormError('预览已过期（规则或例外发生变化），请重新预览。');
        setPreview(null);
      } else if (ae.status === 409 && ae.errorCode === 'UNMATCHED_EXCEPTIONS_PENDING') {
        setFormError('服务端复核发现无法对应的例外，必须人工处理或明确清除。');
      } else {
        setFormError(ae.message || '提交失败');
      }
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && p.onClose()}>
      <div className="modal modal-wide" role="dialog" aria-modal="true">
        <div className="modal-head">
          <h3>编辑全系列 · {title}（当前 r{p.series.current_revision_no}）</h3>
          <button className="modal-close" onClick={p.onClose} disabled={busy} aria-label="关闭">✕</button>
        </div>
        <div className="modal-body">
          {formError && <div className="conflict-banner">{formError}</div>}
          <div className="form-grid">
            <div className="field">
              <label>锚定本地日期</label>
              <input type="date" value={anchorDate} onChange={(e) => { setAnchorDate(e.target.value); setPreview(null); }} />
            </div>
            <div className="field">
              <label>锚定当地钟点</label>
              <input type="time" step={60} value={anchorTime} onChange={(e) => { setAnchorTime(e.target.value); setPreview(null); }} />
            </div>
            <div className="field">
              <label>每隔周数</label>
              <input type="number" min={1} value={intervalWeeks}
                     onChange={(e) => { setIntervalWeeks(Math.max(1, Number(e.target.value) || 1)); setPreview(null); }} />
            </div>
            <div className="field">
              <label>次数（含跳过/取消候选）</label>
              <input type="number" min={1} max={1000} value={count}
                     onChange={(e) => { setCount(Math.max(1, Number(e.target.value) || 1)); setPreview(null); }} />
            </div>
            <div className="field">
              <label>固定 UTC 持续（分钟）</label>
              <input type="number" min={1} value={duration}
                     onChange={(e) => { setDuration(Math.max(1, Number(e.target.value) || 1)); setPreview(null); }} />
            </div>
            <div className="field">
              <label>两解策略</label>
              <select value={policy} onChange={(e) => { setPolicy(e.target.value as 'earlier' | 'later'); setPreview(null); }}>
                <option value="earlier">早一次</option>
                <option value="later">晚一次</option>
              </select>
            </div>
            <div className="field full">
              <label>星期集合</label>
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
            {ruleAttempt.error && (
              <div className="field full"><div className="resolve-note err">规则校验：{ruleAttempt.error}</div></div>
            )}
          </div>

          {preview ? (
            <RevisionPreviewPanel preview={preview} busy={busy} onConfirm={commit} onBack={() => setPreview(null)} />
          ) : (
            <div className="preview-cta">
              <div className="resolve-note warn">
                改全系列会创建<b>新系列修订</b>：历史已确认会议在 cutover 前封存并保持原 UTC 解释；
                单次例外必须先在下方预览中按候选序号确认对应关系，无法对应的不会自动接给另一场。
              </div>
              <button className="btn" onClick={fetchPreview} disabled={busy || !ruleAttempt.rule}>
                预览旧 → 新对应关系
              </button>
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button className="btn ghost" onClick={p.onClose} disabled={busy}>关闭</button>
        </div>
      </div>
    </div>
  );
}

function RevisionPreviewPanel(props: {
  preview: RevisionPreview;
  busy: boolean;
  onConfirm: (carry: boolean) => void;
  onBack: () => void;
}) {
  const { preview: pv } = props;
  return (
    <div className="revision-preview">
      <div className="rp-summary">
        <div>新规则候选 <b>{pv.new_candidates.length}</b> 次 ｜ cutover UTC 分钟 <b>{pv.cutover_utc_min}</b></div>
        <div>
          可携带例外 <b>{pv.carried.length}</b> ｜ 无法对应 <b className={pv.unmatched_count ? 'warn-text' : ''}>{pv.unmatched_count}</b>
          ｜ 历史封存 <b>{pv.sealed_history.length}</b>
        </div>
      </div>

      {pv.carried.length > 0 && (
        <div className="rp-section">
          <div className="rp-title">✅ 可携带的单次例外（严格按候选序号对应）</div>
          <div className="rp-table">
            {pv.carried.map((c) => (
              <div className="rp-row" key={c.new_instance_key}>
                <span>#{c.candidate_no}</span>
                <span>{c.old_date} → {c.new_date}</span>
                <span>{c.exception_kind === 'cancel' ? '墓碑' : '改期'}</span>
                <code>{c.old_instance_key} → {c.new_instance_key}</code>
              </div>
            ))}
          </div>
        </div>
      )}

      {pv.unmatched_exceptions.length > 0 && (
        <div className="rp-section">
          <div className="rp-title warn-text">⚠ 无法对应的例外（需人工处理，不会按当前排序拼接）</div>
          <div className="rp-table">
            {pv.unmatched_exceptions.map((u) => (
              <div className="rp-row warn" key={u.instance_key}>
                <span>#{u.candidate_no ?? '-'}</span>
                <span>{u.exception_kind === 'cancel' ? '墓碑' : '改期'}</span>
                <code>{u.instance_key}</code>
                <span className="reason">{reasonText(u.reason)}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {pv.sealed_history.length > 0 && (
        <div className="rp-section">
          <div className="rp-title">🔒 cutover 前历史封存（保持原 UTC，不重算）</div>
          <div className="rp-table compact">
            {pv.sealed_history.slice(0, 8).map((s) => (
              <div className="rp-row" key={(s as { instance_key: string }).instance_key}>
                <span>#{(s as { candidate_no: number }).candidate_no}</span>
                <code>{(s as { instance_key: string }).instance_key}</code>
              </div>
            ))}
            {pv.sealed_history.length > 8 && <div className="rp-row">… 另 {pv.sealed_history.length - 8} 处</div>}
          </div>
        </div>
      )}

      <div className="rp-actions">
        <button className="btn ghost" onClick={props.onBack} disabled={props.busy}>返回修改规则</button>
        <button className="btn danger-ghost" onClick={() => props.onConfirm(false)} disabled={props.busy}>
          清除全部旧例外并提交
        </button>
        <button className="btn" onClick={() => props.onConfirm(true)}
                disabled={props.busy || pv.unmatched_count > 0}
                title={pv.unmatched_count > 0 ? '存在无法对应的例外，需先人工处理' : ''}>
          保留可携带例外并提交
        </button>
      </div>
    </div>
  );
}

function reasonText(reason: string): string {
  switch (reason) {
    case 'new_count_shorter':
      return '新系列次数更短，没有同序号候选';
    case 'target_candidate_skipped':
      return '新规则同序号候选为零解跳过';
    case 'old_instance_missing':
      return '旧候选已不存在';
    default:
      return reason;
  }
}
