/** Thin v3 client: no plan construction, model prompts, or browser persistence. */
export function readHealth(body) {
  if (!body || body.status !== 'ok' || body.mode !== 'development_preview' ||
      body.production_enabled !== false || typeof body.rag_configured !== 'boolean' ||
      typeof body.rag_tier2_configured !== 'boolean' || typeof body.inference_backend !== 'string')
    throw new Error('incompatible_health');
  return {backend:body.inference_backend,rag:body.rag_configured,tier2:body.rag_tier2_configured,
          slm:body.slm_configured===true,
          model:typeof body.slm_model==='string'?body.slm_model:null,
          dailyModel:typeof body.daily_slm_model==='string'?body.daily_slm_model:null};
}

export function responseProvider(turn) {
  return turn?.status === 'awaiting_user' ? 'AFA · 모델 호출 없음' :
    turn?.trace?.slm_fallback_used === true ? 'RuleBaselineFallback · 규칙 대체 안내' :
    turn?.trace?.slm_mode ? 'SLM · 가드레일 검증 응답' : '런타임 · 모델 호출 없음';
}

export function readRoutineApproval(body) {
  if (!body || body.mode!=='development_preview' || body.production_enabled!==false ||
      body.requires_approval!==true || body.saved!==false || body.persisted_to_db!==false ||
      body.preview_applied!==true || !Number.isInteger(body.previous_revision) ||
      body.next_revision!==body.previous_revision+1 || !Array.isArray(body.routine_diff) ||
      !Array.isArray(body.updated_routine) || !body.aws_handoff_payload)
    throw new Error('incompatible_approval_response');
  return body;
}

export async function routineJson(path, body, fetcher=globalThis.fetch.bind(globalThis)) {
  const response=await fetcher(path,{method:body===undefined?'GET':'POST',cache:'no-store',
    headers:{'Content-Type':'application/json'},...(body===undefined?{}:{body:JSON.stringify(body)}),
    signal:AbortSignal.timeout(15000)});
  if(!response.ok)throw new Error(response.status===409?'routine_conflict':'routine_request_failed');
  return response.json();
}

export function readMirror(body, userId='default', now=Date.now()) {
  if (!body || body.user_id !== userId || body.mode !== 'development_preview' ||
      body.output_only !== true || body.requires_approval !== true || body.saved !== false ||
      body.production_enabled !== false || !['ready','held','empty'].includes(body.status))
    throw new Error('incompatible_mirror');
  if (body.status === 'held') return {status:'held',reason:typeof body.hold_reason==='string'?body.hold_reason:'앱에서 루틴 안전 확인이 필요해요'};
  if (body.status === 'empty' || !Number.isFinite(Date.parse(body.expires_at)) || Date.parse(body.expires_at)<=now)
    return {status:'empty'};
  // This projection deliberately drops raw calendar, OAuth and slm_debug fields.
  return {status:'ready',briefing:body.briefing_message,weather:body.weather,
    schedule:body.schedule_signal,timeline:body.timeline,routine:body.routine,refs:body.evidence_refs,
    expires:Date.parse(body.expires_at)};
}

export async function mirrorJson({userId='default',apiKey='',fetcher=globalThis.fetch.bind(globalThis)}={}) {
  const response=await fetcher('/proactive/mirror/latest?'+new URLSearchParams({user_id:userId}),{
    method:'GET',cache:'no-store',headers:apiKey?{'X-Ppopy-Proactive-Key':apiKey}:{},signal:AbortSignal.timeout(15000)});
  if(!response.ok)throw new Error('mirror_request_failed');
  return readMirror(await response.json(),userId);
}

export function readTurn(body, requestId) {
  if (!body || body.schema_version !== 'v3.0' || body.request_id !== requestId ||
      body.mode !== 'development_preview' || body.production_enabled !== false ||
      body.saved !== false || body.requires_approval !== true ||
      !['awaiting_user', 'completed', 'held'].includes(body.status) ||
      typeof body.message !== 'string' || !Array.isArray(body.questions) ||
      !Array.isArray(body.evidence_refs) || body.evidence_refs.some(v => typeof v !== 'string') ||
      (body.hold_reason != null && typeof body.hold_reason !== 'string') ||
      'recommendation_plan' in body) throw new Error('incompatible_response');
  if (body.status === 'awaiting_user') {
    if (body.questions.length !== 1) throw new Error('incompatible_question');
    const q = body.questions[0];
    if (typeof q.id !== 'string' || !q.id || typeof q.text !== 'string' || !q.text ||
        !Number.isInteger(q.turn_index) || q.turn_index < 1 || !Array.isArray(q.choices) ||
        !q.choices.length || q.choices.some(c => typeof c.id !== 'string' || !c.id || typeof c.label !== 'string' || !c.label) ||
        new Set(q.choices.map(c => c.id)).size !== q.choices.length) throw new Error('incompatible_question');
  } else if (body.questions.length) throw new Error('incompatible_response');
  return body;
}

export function choiceRequest(turn, choiceId) {
  const q = turn.questions[0];
  if (turn.status !== 'awaiting_user' || !q?.choices.some(c => c.id === choiceId)) throw new Error('inactive_choice');
  return {
    schema_version: 'v3.0', deployment_context: 'synthetic_test', request_id: turn.request_id,
    choice_selection: {
      turn_index: q.turn_index,
      // The team CLI maps this explicit control to afa.stop; it is not a KB answer.
      question_id: choiceId === 'stop' ? 'afa.stop' : q.id,
      choice_id: choiceId,
    },
  };
}

export function readDaily(body) {
  if (!body || body.mode !== 'development_preview' || body.production_enabled !== false ||
      body.requires_approval !== true || body.saved !== false || body.ephemeral_cache !== true ||
      body.persisted_to_routine !== false || typeof body.cache_hit !== 'boolean' ||
      typeof body.routine_hash !== 'string' || !Array.isArray(body.routine) ||
      body.routine.some(use => !use || typeof use.name !== 'string' || typeof use.schedule !== 'string') ||
      !body.weather || !['known','unknown'].includes(body.weather.status) ||
      !body.calendar || !['google_calendar','synthetic_calendar'].includes(body.calendar.source) ||
      !Array.isArray(body.calendar.events) || body.calendar.events.some(event =>
        !event || typeof event.title !== 'string' || typeof event.start !== 'string' || typeof event.end !== 'string') ||
      !body.calendar_hint || body.calendar_hint.source !== 'calendar_hint' ||
      !['unknown','morning','afternoon','evening','multiple'].includes(body.calendar_hint.outdoor_window) ||
      !['unknown','outdoor','exercise','extended_outing'].includes(body.calendar_hint.activity_hint))
    throw new Error('incompatible_daily_response');
  readTurn(body.recommendation, body.recommendation?.request_id);
  if (body.recommendation.status === 'awaiting_user' || body.recommendation.status === 'held' && body.cache_hit)
    throw new Error('incompatible_daily_response');
  return body;
}

export async function dailyJson(path, {method = 'GET', body} = {}) {
  const response = await fetch(path, {
    method, headers: {'Content-Type':'application/json'}, cache:'no-store',
    ...(body === undefined ? {} : {body: JSON.stringify(body)}), signal:AbortSignal.timeout(60000),
  });
  if (!response.ok) throw new Error('daily_request_failed');
  return response.json();
}

export class PreviewClient {
  constructor(fetcher = globalThis.fetch.bind(globalThis), newId = () => crypto.randomUUID(), locationProvider = null) {
    this.locationProvider = locationProvider;
    this.fetcher = fetcher; this.newId = newId; this.turn = null; this.busy = false;
  }
  async send(payload, path = '/v3/turns') {
    if (this.busy) throw new Error('busy');
    this.busy = true;
    this.turn = null; // Unknown outcome must not leave a replayable old button.
    try {
      const response = await this.fetcher(path, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
        signal: AbortSignal.timeout(60000),
      });
      if (!response.ok) throw new Error(`http_${response.status}`);
      this.turn = readTurn(await response.json(), payload.request_id);
      return this.turn;
    } finally { this.busy = false; }
  }
  async start(goal, products) {
    if (!PURPOSES.some(p => p.id === goal)) return Promise.reject(new Error('purpose_required'));
    if (this.busy) throw new Error('busy');
    let region;
    if (this.locationProvider) {
      this.busy = true;
      try {region = await this.locationProvider();} catch {region = undefined;}
      finally {this.busy = false;}
    }
    return this.send({deployment_context:'synthetic_test', request_id:this.newId(), goal,
      ...(products ? {products} : {}), ...(region ? {weather_region:region} : {})}, '/preview/start');
  }
  answer(id) {
    if (!this.turn) return Promise.reject(new Error('inactive_choice'));
    return this.send(choiceRequest(this.turn, id));
  }
}

// Presentation-only copy; IDs and unknown/declined semantics stay server-owned.
export function choiceLabel(question, choice) {
  if (choice.id === 'stop') return '확인한 내용으로 마치기';
  if (question.id.split('|').at(-1) === 'context.product_discomfort') {
    if (choice.id === 'ordinary') return '아니오';
    if (choice.id === 'exception') return '예';
  }
  return choice.label;
}

export const PURPOSES = [
  {id:'review', label:'현재 루틴 확인', description:'세안·보습·자외선 보호의 기본 사용 습관'},
  {id:'comfort', label:'불편한 사용 살피기', description:'살펴볼 제품을 골라 그 사용에 집중'},
  {id:'combination', label:'함께 쓰는 방법 확인', description:'두 제품을 바르는 방식과 밀림 확인'},
  {id:'detail', label:'선택적 상세 점검', description:'기본 점검에 물 온도·세안 도구·보습감까지'},
];

export function groupChoices(question) {
  const groups = {answers:[], secondary:[], other:[], finish:[]};
  for (const choice of question.choices) {
    const group = choice.id === 'stop' ? 'finish' :
      ['unknown','skipped','skip'].includes(choice.id) ? 'secondary' :
      ['declined','not_applicable','conflicting'].includes(choice.id) ? 'other' : 'answers';
    groups[group].push(choice);
  }
  return groups;
}
