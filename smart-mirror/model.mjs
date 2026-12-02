// Strict display projections: never retain debug fields or leak raw calendar events into recommendations.
const text = (v, max = 4000) => typeof v === 'string' ? v.slice(0, max) : '';
const number = v => typeof v === 'number' && Number.isFinite(v) ? v : null;
const array = v => Array.isArray(v) ? v : [];
const windows = {morning:'오전 야외 일정',afternoon:'오후 야외 일정',evening:'저녁 야외 일정',multiple:'여러 시간대 야외 일정'};
const activities = {outdoor:'야외 활동',exercise:'운동',extended_outing:'긴 외출'};
export const slots = ['morning', 'afternoon', 'evening'];
export const slotNames = {morning:'아침',afternoon:'오후',evening:'저녁'};
export const scheduleNames = {morning:'아침',evening:'저녁',both:'아침 · 저녁'};

export function project(data, userId, now = Date.now()) {
  if (!data || data.user_id !== userId || data.mode !== 'development_preview' ||
      data.production_enabled !== false || data.output_only !== true ||
      data.requires_approval !== true || data.saved !== false ||
      !['ready','held','empty'].includes(data.status)) throw new Error('invalid_contract');
  // Safety status is handled first. Never copy a stale/poisoned briefing into HOLD.
  if (data.status === 'held') return {status:'held',reason:text(data.hold_reason,1000) || '앱에서 루틴 안전 확인이 필요해요'};
  if (data.status === 'empty') return {status:'empty'};
  const expiry = Date.parse(data.expires_at);
  if (!Number.isFinite(expiry) || expiry <= now) return {status:'empty',expired:true};
  const weather = data.weather?.status === 'known' ? {
    temperature:number(data.weather.temperature_c),humidity:number(data.weather.humidity_pct),
    uv:number(data.weather.uv_index_max),tempDelta:number(data.weather.temp_delta_c),
    humidityDelta:number(data.weather.humidity_delta_pct),
    badges:array(data.weather.change_badges).slice(0,8).map(v=>text(v,80)),
  } : null;
  const signal = data.schedule_signal?.status === 'known' ? data.schedule_signal : null;
  // Keep actual event timing: a pre_event may be in the morning, not necessarily afternoon.
  const timeline = array(data.timeline).slice(0,4).map(v=>({
    slot:v.slot,
    title:text(v.title,80),summary:text(v.summary,240),label:text(v.time_label,32),
  })).filter(v=>[...slots,'pre_event'].includes(v.slot));
  return {status:'ready',expiry,weather,timeline,
    briefing:text(data.briefing_message,16000),
    schedule:[windows[signal?.outdoor_window],activities[signal?.activity_hint]].filter(Boolean),
    routine:array(data.routine).slice(0,12).map(v=>({name:text(v.name,200),
      schedule:scheduleNames[v.schedule] || '시간 미확인',order:Number.isInteger(v.order)?v.order:null})),
    refs:array(data.evidence_refs).filter(v=>typeof v==='string' && /^(ref|catalog):[\w.:-]+$/.test(v)).slice(0,32),
    generated:text(data.generated_at,60),
  };
}

export function projectCalendar(data, userId) {
  if (!data || data.user_id !== userId || data.mode !== 'development_preview' ||
      !['google_calendar', 'synthetic_calendar'].includes(data.source) ||
      !['known', 'unknown'].includes(data.status)) throw new Error('invalid_contract');
  const validEvents = array(data.events)
    .map(v => ({
      title: text(v?.title || '제목 없음', 160),
      start: text(v?.start, 64),
      end: text(v?.end, 64),
      startMs: Date.parse(v?.start),
      endMs: Date.parse(v?.end),
    }))
    .filter(v => Number.isFinite(v.startMs) && Number.isFinite(v.endMs) && v.endMs > v.startMs)
    .sort((a, b) => a.startMs - b.startMs);
  const visibleLimit = 8;
  return {
    status: data.status,
    source: data.source,
    configured: Boolean(data.configured),
    connected: Boolean(data.connected),
    date: text(data.date, 20),
    events: validEvents.slice(0, visibleLimit).map(({title, start, end}) => ({title, start, end})),
    extraCount: Math.max(0, validEvents.length - visibleLimit),
  };
}

export function settings(config = {}) {
  // API keys belong in a local runtime object, never in URLs or browser storage.
  return {userId:text(config.userId || 'default',120),
    apiKey:text(config.apiKey,4096),pollMs:Math.min(900000,Math.max(300000,Number(config.pollMs)||600000))};
}

async function fetchProactiveJson(path, config, {fetcher = fetch, signal} = {}) {
  const headers = {Accept:'application/json'};
  if (config.apiKey) headers['X-Ppopy-Proactive-Key'] = config.apiKey;
  const response = await fetcher(`${path}?user_id=${encodeURIComponent(config.userId)}`, {
    method:'GET',headers,cache:'no-store',credentials:'same-origin',signal,
  });
  if (!response.ok) throw new Error(response.status === 401 ? 'unauthorized' : 'network');
  return response.json();
}

export async function getLatest(config, options) {
  return fetchProactiveJson('/proactive/mirror/latest', config, options);
}

export async function getCalendar(config, options) {
  return fetchProactiveJson('/proactive/mirror/calendar', config, options);
}
