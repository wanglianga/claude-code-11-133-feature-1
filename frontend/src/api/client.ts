/** 后端 API 客户端：token 管理、operation_id 注入、统一错误。 */

export const TOKEN_KEY = 'ftc_token_v1';
export const USER_KEY = 'ftc_user_v1';
export const ZONE_KEY = 'ftc_zone_v1';
export const VIEW_KEY = 'ftc_view_v1';

export interface UserInfo {
  id: number;
  username: string;
  display_name: string;
}

export interface CalendarInfo {
  id: number;
  owner_id: number;
  name: string;
  color: string;
  is_visible: boolean;
  created_at?: string | null;
}

export interface EventInfo {
  id: number;
  uid: string;
  calendar_id: number;
  title: string;
  description: string;
  created_zone_id: string;
  start_utc_min: number;
  end_utc_min: number;
  duration_min: number;
  revision: number;
  seed_key?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface Candidate {
  utc_min: number;
  offset_min: number;
  segment_index: number;
  utc_label: string;
  local_label: string;
}

export interface OffsetTable {
  schema: string;
  epoch_utc: string;
  zones: Array<{
    id: string;
    name: string;
    description?: string;
    segments: Array<{ start_utc_min: number; end_utc_min: number; offset_min: number }>;
  }>;
}

export interface GeometryPiece {
  start_utc_min: number;
  end_utc_min: number;
  start_local_min: number;
  end_local_min: number;
  offset_min: number;
}

export interface Slice {
  key: string;
  event_uid: string;
  event_no: number;
  kind?: 'event' | 'series';
  series_uid?: string;
  series_id?: number;
  instance_key?: string;
  candidate_no?: number;
  series_revision_no?: number;
  instance_status?: 'scheduled' | 'skipped' | 'rescheduled' | 'cancelled';
  frozen?: boolean;
  exception_kind?: 'reschedule' | 'cancel' | null;
  calendar_id: number;
  calendar_name: string;
  color: string;
  title: string;
  description: string;
  created_zone_id: string;
  revision: number;
  date: string;
  start_utc_min: number;
  end_utc_min: number;
  start_local_min: number;
  end_local_min: number;
  layout_start: number;
  layout_end: number;
  geometry: GeometryPiece[];
}

export interface Anomaly {
  kind: 'gap' | 'fold';
  start_min: number;
  end_min: number;
  segments?: number[];
  candidates?: Candidate[];
}

export interface LayoutAssignment {
  key: string;
  event_uid: string;
  event_no: number;
  group_id: number;
  col: number;
  cols: number;
  start: number;
  end: number;
}

export interface LayoutGroup {
  group_id: number;
  item_keys: string[];
  event_uids: string[];
  max_columns: number;
  range_start: number;
  range_end: number;
}

export interface DayPayload {
  date: string;
  anomalies: Anomaly[];
  slices: Slice[];
  layout: {
    items: Array<Record<string, unknown>>;
    groups: LayoutGroup[];
    assignments: Record<string, LayoutAssignment>;
  };
  layout_problems: string[];
}

export interface GridResponse {
  zone: { id: string; name: string };
  start_date: string;
  days: number;
  end_date: string;
  table_epoch_utc: string;
  days_payload: DayPayload[];
  events: EventInfo[];
  series_occurrences?: SeriesOccurrence[];
  conflict_pairs: Array<{ event_uid_a: string; event_uid_b: string }>;
}

// ---------------------------------------------------------------------------
// 有限周期系列
// ---------------------------------------------------------------------------

export interface SeriesRule {
  anchor_date: string;
  anchor_minute: number;
  zone_id: string;
  interval_weeks: number;
  weekdays: number[];
  occurrence_count: number;
  ambiguity_policy: 'earlier' | 'later';
  duration_min: number;
}

export interface SeriesCandidate {
  candidate_no: number;
  date: string;
  local_min: number;
  local_label: string;
  status: 'scheduled' | 'skipped';
  start_utc_min: number | null;
  end_utc_min: number | null;
  offset_min: number | null;
  chosen: 'earlier' | 'later' | 'unique' | null;
  instance_key: string;
}

export interface SeriesInfo {
  id: number;
  uid: string;
  calendar_id: number;
  title: string;
  description: string;
  current_revision_no: number;
  current_rule?: SeriesRule;
  zone_signature?: string;
  cutover_utc_min?: number | null;
  candidates?: SeriesCandidate[];
  created_at?: string | null;
  updated_at?: string | null;
}

export interface SeriesException {
  id: number;
  series_id: number;
  revision_no: number;
  instance_key: string;
  candidate_no: number;
  original_local_min: number;
  kind: 'reschedule' | 'cancel';
  new_start_utc_min: number | null;
  new_end_utc_min: number | null;
  note: string;
  created_at?: string | null;
}

export interface SeriesOccurrence {
  instance_key: string;
  series_id: number;
  series_uid: string;
  revision_no: number;
  candidate_no: number;
  original_date: string;
  original_local_min: number;
  baseline_status: 'scheduled' | 'skipped';
  status: 'scheduled' | 'skipped' | 'rescheduled' | 'cancelled';
  start_utc_min: number | null;
  end_utc_min: number | null;
  duration_min: number | null;
  frozen: boolean;
  exception_kind: 'reschedule' | 'cancel' | null;
  exception_id: number | null;
  offset_min: number | null;
  calendar_id: number;
  title: string;
  description: string;
  created_zone_id: string;
}

export interface RevisionMapping {
  candidate_no: number;
  old_instance_key: string;
  new_instance_key: string;
  old_date: string;
  new_date: string;
  exception_kind: 'reschedule' | 'cancel';
  new_start_utc_min: number | null;
  new_end_utc_min: number | null;
}

export interface UnmatchedException {
  instance_key: string;
  exception_kind: 'reschedule' | 'cancel';
  candidate_no?: number;
  new_instance_key?: string;
  reason: string;
  new_start_utc_min?: number | null;
  new_end_utc_min?: number | null;
}

export interface RevisionPreview {
  series_uid: string;
  series_id: number;
  current_revision_no: number;
  old_rule: SeriesRule;
  new_rule: SeriesRule;
  cutover_utc_min: number;
  carried: RevisionMapping[];
  unmatched_exceptions: UnmatchedException[];
  sealed_history: unknown[];
  new_candidates: SeriesCandidate[];
  replaced_old_instances: unknown[];
  preview_token: string;
  unmatched_count: number;
}

export interface LocalTimeInput {
  date: string;
  minute_of_day: number;
  choice?: 'earlier' | 'later' | number | null;
}

export interface EventCreateBody {
  calendar_id: number;
  title: string;
  description?: string;
  created_zone_id: string;
  start: LocalTimeInput;
  end: LocalTimeInput;
  operation_id?: string;
}

export interface EventUpdateBody {
  title?: string;
  description?: string;
  calendar_id?: number;
  created_zone_id?: string;
  start?: LocalTimeInput;
  end?: LocalTimeInput;
  start_utc_min?: number;
  end_utc_min?: number;
  expected_revision?: number;
  operation_id?: string;
}

export interface MutationResult {
  event: EventInfo;
  conflicts?: EventInfo[];
  conflict_count?: number;
  operation_id?: string;
}

export class ApiClientError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    const d = detail as { message?: string; error?: string } | null;
    super(d?.message || `请求失败 (${status})`);
    this.name = 'ApiClientError';
    this.status = status;
    this.detail = detail;
  }
  get errorCode(): string | undefined {
    return (this.detail as { error?: string } | null)?.error;
  }
}

export function newOperationId(): string {
  const rnd =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID().replace(/-/g, '')
      : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  return `op-${rnd}`;
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}
export function saveAuth(token: string, user: UserInfo): void {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}
export function loadUser(): UserInfo | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as UserInfo) : null;
  } catch {
    return null;
  }
}
export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

async function request<T>(method: string, path: string, body?: unknown, operationId?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (operationId) headers['X-Operation-Id'] = operationId;
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (networkErr) {
    throw new ApiClientError(0, { error: 'NETWORK_ERROR', message: `网络请求失败：${(networkErr as Error).message}` });
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    // 令牌失效：清理本地会话并通知 App 回到登录页（登录/注册接口的 401 除外）
    if (res.status === 401 && !path.startsWith('/auth/')) {
      clearAuth();
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new Event('ftc:unauthorized'));
      }
    }
    throw new ApiClientError(res.status, data?.detail ?? data);
  }
  return data as T;
}

export const api = {
  register: (username: string, displayName: string, password: string) =>
    request<{ token: string; user: UserInfo }>('POST', '/auth/register', {
      username,
      display_name: displayName,
      password,
    }),
  login: (username: string, password: string) =>
    request<{ token: string; user: UserInfo }>('POST', '/auth/login', { username, password }),
  me: () => request<UserInfo>('GET', '/auth/me'),
  logout: () => request<{ ok: boolean }>('POST', '/auth/logout'),

  table: () => request<OffsetTable>('GET', '/tz/table'),
  resolveLocal: (zoneId: string, date: string, minuteOfDay: number) =>
    request<{ count: number; status: string; solutions: Candidate[] }>('POST', '/tz/resolve-local', {
      zone_id: zoneId,
      date,
      minute_of_day: minuteOfDay,
    }),

  calendars: () => request<{ calendars: CalendarInfo[] }>('GET', '/calendars'),
  createCalendar: (name: string, color: string) =>
    request<{ calendar: CalendarInfo }>('POST', '/calendars', { name, color }),
  updateCalendar: (id: number, patch: Partial<Pick<CalendarInfo, 'name' | 'color' | 'is_visible'>>) =>
    request<{ calendar: CalendarInfo }>('PATCH', `/calendars/${id}`, patch),
  deleteCalendar: (id: number) => request<{ ok: boolean }>('DELETE', `/calendars/${id}`),

  events: (params?: Record<string, number>) => {
    const qs = params ? '?' + new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString() : '';
    return request<{ events: EventInfo[] }>('GET', `/events${qs}`);
  },
  event: (uid: string) => request<{ event: EventInfo; conflicts: EventInfo[] }>('GET', `/events/${uid}`),
  createEvent: (body: EventCreateBody, opId?: string) =>
    request<MutationResult>('POST', '/events', body, opId ?? body.operation_id),
  updateEvent: (uid: string, body: EventUpdateBody, opId?: string) =>
    request<MutationResult>('PATCH', `/events/${uid}`, body, opId ?? body.operation_id),
  moveEvent: (uid: string, body: { start_utc_min: number; duration_min?: number; expected_revision?: number; operation_id?: string }, opId?: string) =>
    request<MutationResult>('POST', `/events/${uid}/move`, body, opId ?? body.operation_id),
  deleteEvent: (uid: string, operationId?: string, expectedRevision?: number) =>
    request<{ ok: boolean; deleted_uid: string; operation_id: string }>(
      'DELETE',
      `/events/${uid}${expectedRevision !== undefined ? `?expected_revision=${expectedRevision}` : ''}`,
      undefined,
      operationId,
    ),
  operation: (opId: string) =>
    request<{ operation_id: string; kind: string; status_code: number; completed: boolean; response: unknown }>(
      'GET',
      `/operations/${encodeURIComponent(opId)}`,
    ),

  grid: (zoneId: string, startDate: string, days: number, calendarId?: number | null) => {
    const p = new URLSearchParams({ zone_id: zoneId, start_date: startDate, days: String(days) });
    if (calendarId != null) p.set('calendar_id', String(calendarId));
    return request<GridResponse>('GET', `/calendar/grid?${p.toString()}`);
  },
  dayLayout: (zoneId: string, date: string, calendarId?: number | null) => {
    const p = new URLSearchParams({ zone_id: zoneId, date });
    if (calendarId != null) p.set('calendar_id', String(calendarId));
    return request<{ zone: { id: string; name: string }; day: DayPayload; conflict_pairs: unknown[] }>(
      'GET',
      `/calendar/day-layout?${p.toString()}`,
    );
  },

  // ----- 有限周期系列 -----
  listSeries: (calendarId?: number | null) => {
    const qs = calendarId != null ? `?calendar_id=${calendarId}` : '';
    return request<{ series: SeriesInfo[] }>('GET', `/series${qs}`);
  },
  createSeries: (body: {
    calendar_id: number;
    title: string;
    description?: string;
    rule: SeriesRule;
    operation_id?: string;
  }) =>
    request<{
      series: SeriesInfo;
      candidate_count: number;
      scheduled_count: number;
      skipped_count: number;
      operation_id?: string;
    }>('POST', '/series', body, body.operation_id),
  seriesDetail: (uid: string) =>
    request<{
      series: SeriesInfo;
      revisions: Array<{ revision_no: number; is_current: boolean; rule: SeriesRule; cutover_utc_min: number | null }>;
      exceptions: SeriesException[];
      frozen_instances: unknown[];
    }>('GET', `/series/${uid}`),
  revisionPreview: (uid: string, rule: SeriesRule) =>
    request<RevisionPreview>('POST', `/series/${uid}/revision-preview`, { rule }),
  commitRevision: (
    uid: string,
    body: {
      rule: SeriesRule;
      carry_exceptions: boolean;
      preview_token: string;
      expected_revision?: number;
      operation_id?: string;
    },
  ) => request<Record<string, unknown>>('POST', `/series/${uid}/revision`, body, body.operation_id),
  rescheduleInstance: (
    uid: string,
    instanceKey: string,
    body: {
      new_start_utc_min: number;
      new_end_utc_min: number;
      note?: string;
      expected_revision?: number;
      operation_id?: string;
    },
  ) =>
    request<{ exception: SeriesException; conflicts: unknown[]; conflict_count: number; operation_id?: string }>(
      'POST',
      `/series/${uid}/instances/${encodeURIComponent(instanceKey)}/reschedule`,
      body,
      body.operation_id,
    ),
  cancelInstance: (
    uid: string,
    instanceKey: string,
    body: { note?: string; expected_revision?: number; operation_id?: string } = {},
  ) =>
    request<{ exception: SeriesException; tombstone: boolean; operation_id?: string }>(
      'POST',
      `/series/${uid}/instances/${encodeURIComponent(instanceKey)}/cancel`,
      body,
      body.operation_id,
    ),
  restoreInstance: (uid: string, instanceKey: string) =>
    request<{ ok: boolean; instance_key: string }>(
      'DELETE',
      `/series/${uid}/instances/${encodeURIComponent(instanceKey)}/exception`,
    ),
  offsetPreview: (uid: string, segments: Array<Record<string, number>>, fromLocalMin?: number | null) =>
    request<Record<string, unknown>>('POST', `/series/${uid}/offset-preview`, {
      segments,
      from_local_min: fromLocalMin ?? null,
    }),
};
