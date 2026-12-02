import { useMemo, useRef, useState } from 'react';
import {
  ApiClientError,
  api,
  newOperationId,
  type Candidate,
  type OffsetTable,
  type SeriesException,
  type SeriesOccurrence,
} from '../api/client';
import { getZone, pickCandidate, resolveDateTime, utcToLocal, type Choice } from '../core/tz';
import { hhmmToMin, minToHHMM } from '../utils/date';

export interface InstanceModalTarget {
  occurrence: SeriesOccurrence;
  seriesTitle: string;
  currentRevision: number;
}

interface Props {
  table: OffsetTable;
  target: InstanceModalTarget;
  onClose: () => void;
  onChanged: () => void;
  onEditWholeSeries: (uid: string) => void;
  notify: (text: string, kind?: 'info' | 'success' | 'error') => void;
}

export default function InstanceModal(p: Props) {
  const { occurrence: occ, seriesTitle, currentRevision } = p.target;
  const opIdRef = useRef(newOperationId());
  const zone = getZone(p.table, occ.created_zone_id);
  const existingException: SeriesException | null =
    occ.exception_kind ? ({ kind: occ.exception_kind } as SeriesException) : null;

  // 改期表单默认值：当前生效起点的本地表示
  const initial = useMemo(() => {
    const startUtc = occ.start_utc_min ?? 0;
    const local = utcToLocal(zone, startUtc, p.table);
    return {
      date: local.date,
      time: minToHHMM(local.minute_of_day),
      duration: occ.duration_min ?? 60,
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [date, setDate] = useState(initial.date);
  const [time, setTime] = useState(initial.time);
  const [duration, setDuration] = useState(initial.duration);
  const [choice, setChoice] = useState<Choice | null>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');

  const candidates: Candidate[] = useMemo(() => {
    try {
      return resolveDateTime(zone, date, hhmmToMin(time), p.table);
    } catch {
      return [];
    }
  }, [zone, date, time, p.table]);

  const picked = useMemo(() => {
    if (candidates.length === 0) return null;
    if (candidates.length === 1) return candidates[0];
    if (choice === null) return null;
    try {
      return pickCandidate(candidates, choice);
    } catch {
      return null;
    }
  }, [candidates, choice]);

  async function reschedule() {
    if (!picked) {
      setFormError(candidates.length === 0 ? '新起点在偏移表中不存在（零解），请改选时间' : '回拨两解需明确选择早/晚一次');
      return;
    }
    setBusy(true);
    setFormError('');
    try {
      const res = await api.rescheduleInstance(occ.series_uid, occ.instance_key, {
        new_start_utc_min: picked.utc_min,
        new_end_utc_min: picked.utc_min + duration,
        expected_revision: currentRevision,
        operation_id: opIdRef.current,
      });
      p.notify(`已改期该单次实例（实例键不变）；冲突提示 ${res.conflict_count} 条`, res.conflict_count ? 'info' : 'success');
      p.onChanged();
    } catch (e) {
      handleError(e);
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!window.confirm('确定取消这一次会议吗？\n将保存墓碑，不影响其他次；下次展开不会再冒出原会议。')) return;
    setBusy(true);
    try {
      await api.cancelInstance(occ.series_uid, occ.instance_key, {
        expected_revision: currentRevision,
        operation_id: newOperationId(),
      });
      p.notify('已取消该次（墓碑已保存，实例键保留）', 'success');
      p.onChanged();
    } catch (e) {
      handleError(e);
    } finally {
      setBusy(false);
    }
  }

  async function restore() {
    setBusy(true);
    try {
      await api.restoreInstance(occ.series_uid, occ.instance_key);
      p.notify('已撤销单次例外，实例回到系列规则解释', 'success');
      p.onChanged();
    } catch (e) {
      handleError(e);
    } finally {
      setBusy(false);
    }
  }

  function handleError(e: unknown) {
    const ae = e as ApiClientError;
    if (ae.status === 409 && ae.errorCode === 'REVISION_CONFLICT') {
      p.notify('系列已有更新的修订，请刷新后重试（旧标签未覆盖）', 'error');
      p.onChanged();
      return;
    }
    setFormError(ae.message || '操作失败');
  }

  const statusLabel: Record<string, string> = {
    scheduled: '正常排期',
    rescheduled: '已单次改期',
    cancelled: '已取消（墓碑）',
    skipped: '跳时零解跳过',
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && p.onClose()}>
      <div className="modal" role="dialog" aria-modal="true">
        <div className="modal-head">
          <h3>周期实例 · 第 {occ.candidate_no} 次</h3>
          <button className="modal-close" onClick={p.onClose} disabled={busy} aria-label="关闭">✕</button>
        </div>
        <div className="modal-body">
          {formError && <div className="conflict-banner">{formError}</div>}
          <div className="form-grid">
            <div className="field full">
              <div className="resolve-note ok">
                <b>{seriesTitle}</b><br />
                实例键 <code>{occ.instance_key}</code>（系列号 + 原本地日期时间，永久不变）<br />
                原本地时间：{occ.original_date} {minToHHMM(occ.original_local_min % 1440)} ｜
                当前状态：{statusLabel[occ.status] ?? occ.status}
                {occ.frozen ? ' ｜ 解释已冻结' : ''}
                {occ.exception_kind ? ` ｜ 例外：${occ.exception_kind === 'cancel' ? '取消墓碑' : '改期'}` : ''}
              </div>
            </div>

            <div className="field">
              <label>改期新起点（{occ.created_zone_id} 本地）</label>
              <div className="time-row">
                <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
                <input type="time" step={60} value={time} onChange={(e) => setTime(e.target.value)} />
              </div>
            </div>
            <div className="field">
              <label>UTC 持续（分钟）</label>
              <input type="number" min={1} max={1440} value={duration}
                     onChange={(e) => setDuration(Math.max(1, Number(e.target.value) || 1))} />
            </div>

            {candidates.length === 0 && (
              <div className="field full">
                <div className="resolve-note err">⚠ 该本地时间零解不存在，无法作为改期起点。</div>
              </div>
            )}
            {candidates.length === 2 && (
              <div className="field full">
                <div className="resolve-note warn">回拨重复窗口，请明确选择：</div>
                <div className="choice-list">
                  {candidates.map((c, i) => {
                    const key = i === 0 ? 'earlier' : 'later';
                    const active = choice === key || choice === c.utc_min;
                    return (
                      <button type="button" key={c.utc_min}
                              className={`choice-card ${active ? 'active' : ''}`}
                              onClick={() => setChoice(key as Choice)}>
                        <span className="radio-dot" />
                        <span>
                          <div className="cc-title">{i === 0 ? '早一次' : '晚一次'}</div>
                          <div className="cc-sub">UTC {c.utc_label} ｜ 偏移 {c.offset_min}</div>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            {picked && (
              <div className="field full">
                <div className="resolve-note ok">
                  新 UTC 区间 [{picked.utc_min}, {picked.utc_min + duration})，以实例键覆盖；新日期不会成为实例键。
                </div>
              </div>
            )}
          </div>
        </div>
        <div className="modal-foot">
          <button className="btn danger" onClick={cancel} disabled={busy || occ.status === 'cancelled'}
                  style={{ marginRight: 'auto' }}>
            取消这一次（墓碑）
          </button>
          {existingException && (
            <button className="btn ghost" onClick={restore} disabled={busy}>撤销例外</button>
          )}
          <button className="btn ghost" onClick={() => p.onEditWholeSeries(occ.series_uid)} disabled={busy}>
            编辑全系列
          </button>
          <button className="btn" onClick={reschedule} disabled={busy || !picked}>单次改期</button>
        </div>
      </div>
    </div>
  );
}
