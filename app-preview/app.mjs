import {PreviewClient, choiceLabel, PURPOSES, groupChoices, dailyJson, readDaily, readHealth, responseProvider, mirrorJson} from './client.mjs';
import {showApproval} from './approval.mjs';
import {currentWeatherRegion} from './weather-location.mjs';
const client = new PreviewClient(undefined, undefined, currentWeatherRegion);
const content = document.querySelector('#content');
const status = document.querySelector('#status');
let selectedGoal = null;
let selectedProducts = [];
let catalogQuery = '';
let catalogCategory = '';
let catalogRequest = 0;
function node(tag, text, className) {
  const e = document.createElement(tag); e.textContent = text;
  if (className) e.className = className;
  return e;
}
function button(text, action, primary = false) {
  const b = node('button', text, primary ? 'primary' : '');
  b.type = 'button'; b.addEventListener('click', action); return b;
}
function heading(text) { const h = node('h2', text); h.tabIndex = -1; content.append(h); h.focus(); }
function showPurposes() {
  if (client.busy) return;
  if (!selectedProducts.length) return showCatalog();
  content.replaceChildren(); status.textContent = ''; selectedGoal = null;
  heading('점검 목적을 선택해 주세요');
  const routine = node('ol', '', 'routine-summary');
  for (const p of selectedProducts) routine.append(node('li', p.name+' · '+({morning:'아침',evening:'저녁',both:'아침·저녁'}[p.schedule])));
  content.append(routine, textButton('루틴 수정', showCatalog));
  const choices = node('div', '', 'choices');
  for (const purpose of PURPOSES) {
    const choice = button(purpose.label, () => {
      selectedGoal = purpose;
      run(() => client.start(purpose.id,
        selectedProducts.map(p => ({product_id:p.product_id, version:p.version, schedule:p.schedule}))));
    });
    choice.append(node('span', purpose.description, 'purpose-description'));
    choices.append(choice);
  }
  content.append(choices);
}
function renderPresetButtons(target, onEmpty) {
  dailyJson('/preview/daily/presets').then(body => {
    if (!content.contains(target)) return;
    target.replaceChildren();
    for (const preset of body.presets ?? []) {
      const b = button(preset.label, async () => {
        await dailyAction(async () => {
          status.textContent = '프리셋으로 오늘의 추천을 만들고 있어요.';
          const dailyBody = await dailyJson('/preview/daily/preset', {method:'POST', body:{preset_id:preset.id}});
          await showDaily(null, false, dailyBody);
        });
      });
      b.append(node('span', preset.description + (preset.handoff_summary ? ' · ' + preset.handoff_summary : ''), 'purpose-description'));
      target.append(b);
    }
  }).catch(() => {
    if (onEmpty) onEmpty();
  });
}
function showDailyPresets() {
  content.replaceChildren(); status.textContent = '';
  heading('일일 추천 프리셋 테스트');
  content.append(node('p', '앞단 루틴 점검이 끝난 상태를 가정한 합성 루틴으로 날씨·일정 기반 오늘의 추천을 바로 확인해요.', 'muted'));
  const list = node('div', '', 'choices');
  list.append(node('p', '프리셋을 불러오고 있어요.', 'muted'));
  content.append(list, textButton('전체 루틴 점검으로 이동', showCatalog));
  renderPresetButtons(list, () => {
    if (content.contains(list)) list.replaceChildren(node('p', '프리셋을 불러오지 못했어요.', 'muted'));
  });
}
function showCatalog() {
  content.replaceChildren(); status.textContent = '';
  const presetBox = node('details', '', 'daily-card');
  presetBox.open = true;
  presetBox.append(node('summary', '일일 추천 빠른 테스트 (합성 프리셋)'));
  const presetList = node('div', '', 'choices');
  presetBox.append(presetList, textButton('일일 추천 프리셋 화면만 보기', showDailyPresets));
  content.append(presetBox);
  renderPresetButtons(presetList, () => {
    if (content.contains(presetBox)) presetBox.remove();
  });
  heading('점검할 제품과 사용 순서를 정해 주세요');
  content.append(node('p', '얼굴에 매일 사용하는 테스트 루틴을 구성해 주세요. 제품 정보는 실제 카탈로그에서 불러옵니다.', 'muted'));
  const selected = node('div', '', 'selected-products');
  content.append(selected);
  const start = button('다음 · 점검 목적 선택', showPurposes, true);
  content.append(start);
  function renderSelected() {
    selected.replaceChildren(); start.disabled = selectedProducts.length === 0;
    if (!selectedProducts.length) selected.append(node('p','아래에서 점검할 제품을 추가해 주세요.','muted'));
    for (const [i,p] of selectedProducts.entries()) {
      const row=node('section','','selected-product');
      row.append(node('p',`${i+1}. ${p.name}`,'product-name'), node('p',p.category_label+' · '+p.formula_label,'muted product-meta'));
      const timing=node('select',''); timing.setAttribute('aria-label',p.name+' 사용 시간');
      for(const [v,t] of [['morning','아침'],['evening','저녁'],['both','아침·저녁']]) {
        const option=node('option',t); option.value=v; timing.append(option);
      }
      timing.value=p.schedule; timing.addEventListener('change',()=>{p.schedule=timing.value;});
      row.append(timing);
      const actions=node('div','','secondary-actions');
      const up=textButton('위로',()=>{[selectedProducts[i-1],selectedProducts[i]]=[p,selectedProducts[i-1]];renderSelected();});
      up.disabled=i===0; up.setAttribute('aria-label',p.name+' 위로');
      const down=textButton('아래로',()=>{[selectedProducts[i],selectedProducts[i+1]]=[selectedProducts[i+1],p];renderSelected();});
      down.disabled=i===selectedProducts.length-1; down.setAttribute('aria-label',p.name+' 아래로');
      actions.append(up,down,textButton('삭제',()=>{selectedProducts.splice(i,1);renderSelected();search();}));
      row.append(actions); selected.append(row);
    }
  }
  renderSelected();
  const form=node('form','','catalog-search');
  const label=node('label','제품명·브랜드 검색'); label.htmlFor='catalog-query';
  const input=node('input',''); input.id='catalog-query'; input.type='search'; input.value=catalogQuery; input.maxLength=120;
  const categories=node('select',''); categories.setAttribute('aria-label','카테고리');
  for(const [v,t] of [['','전체 카테고리'],['toner','스킨/토너'],['serum','에센스/세럼/앰플'],['cream','크림'],['lotion','로션'],['sunscreen','썬케어'],['cleanser','클렌저']]) {
    const option=node('option',t); option.value=v; categories.append(option);
  }
  categories.value=catalogCategory;
  const submit=button('검색',()=>{}); submit.type='submit';
  form.append(label,input,categories,submit);content.append(form);
  const results=node('div','','catalog-results');content.append(results);
  async function search() {
    const request=++catalogRequest;catalogQuery=input.value;catalogCategory=categories.value;
    results.replaceChildren(node('p','제품을 찾고 있어요.','muted'));
    try {
      const response=await fetch('/preview/catalog?'+new URLSearchParams({q:catalogQuery,category:catalogCategory}),{signal:AbortSignal.timeout(10000)});
      if (!response.ok) throw Error('catalog_unavailable');
      const body=await response.json();
      if(request!==catalogRequest || !content.contains(results)) return;
      results.replaceChildren(node('p',`${body.total.toLocaleString()}개 카탈로그 제품 중 ${body.matched.toLocaleString()}개 검색됨`,'muted'));
      if (!body.products.length) results.append(node('p','검색 결과가 없어요. 제품명 일부나 브랜드로 다시 검색해 주세요.'));
      if(!catalogQuery.trim() && !catalogCategory) {
        results.replaceChildren(node('p',`${body.total.toLocaleString()}개 제품에서 제품명·브랜드를 검색하거나 카테고리를 골라 주세요.`, 'muted'));
        return;
      }
      for(const p of body.products) {
        const b=button(p.name,()=>{
          if(selectedProducts.length>=12 || selectedProducts.some(x=>x.product_id===p.product_id)) return;
          selectedProducts.push({...p,schedule:'evening'});renderSelected();search();
        });
        b.append(node('span',p.category_label+' · '+p.formula_label,'purpose-description'));
        if(selectedProducts.some(x=>x.product_id===p.product_id)) {b.disabled=true;b.append(node('span','추가됨','purpose-description'));}
        else if(selectedProducts.length>=12) b.disabled=true;
        results.append(b);
      }
      if(body.matched>body.products.length) results.append(node('p','검색어를 더 입력하면 원하는 제품을 좁힐 수 있어요.','muted'));
    } catch {
      if(request!==catalogRequest || !content.contains(results)) return;
      results.replaceChildren(node('p','카탈로그를 불러오지 못했어요. 서버의 카탈로그 연결을 확인해 주세요.'),button('다시 불러오기',search));
    }
  }
  form.addEventListener('submit',e=>{e.preventDefault();search();});
  categories.addEventListener('change',search);search();
}
function textButton(text, action) {
  const b = button(text, action); b.className = 'text-action'; return b;
}
function render(turn) {
  content.replaceChildren();
  content.append(node('p',responseProvider(turn),'provider-badge'));
  if (selectedGoal) {
    const purpose = node('div', '', 'purpose-summary');
    purpose.append(node('span', selectedGoal.label), textButton('목적 바꾸기', showPurposes));
    content.append(purpose);
    if(selectedProducts.length) {
      const routine=node('details','','routine-summary');routine.append(node('summary','점검 중인 루틴 보기'));
      const list=node('ol','');for(const p of selectedProducts) list.append(node('li',p.name+' · '+p.category_label+' · '+({morning:'아침',evening:'저녁',both:'아침·저녁'}[p.schedule])));
      routine.append(list);content.append(routine);
    }
  }
  if (turn.status === 'awaiting_user') {
    const q = turn.questions[0]; heading(q.text);
    const choices = node('div', '', 'choices');
    const groups = groupChoices(q);
    const answer = c => () => run(() => client.answer(c.id));
    for (const c of groups.answers) choices.append(button(choiceLabel(q,c), answer(c)));
    content.append(choices);
    const secondary = node('div', '', 'secondary-actions');
    for (const c of groups.secondary) secondary.append(textButton(
      ['skip','skipped'].includes(c.id) ? '건너뛰기' : choiceLabel(q,c), answer(c)));
    content.append(secondary);
    if (groups.other.length) {
      const other = node('details', '', 'other-answers'); other.append(node('summary', '다른 답변'));
      for (const c of groups.other) other.append(textButton(choiceLabel(q,c), answer(c)));
      content.append(other);
    }
    if (groups.finish.length) {
      const finish = node('div', '', 'finish-actions');
      for (const c of groups.finish) finish.append(textButton(choiceLabel(q,c), answer(c)));
      content.append(finish);
    }
  } else {
    heading(turn.status === 'held' ? '추가 확인이 필요해요' : '점검 결과');
    if(turn.status==='held')content.append(node('p',turn.hold_reason || '안전 확인을 위해 안내를 보류해요.','hold-banner'));
    // The preview's result includes specific withheld scopes; do not repeat
    // the same reasons and internal stop codes above the result.
    // Text only: model content must not create HTML, links or executable markup.
    const answer = node('div', '', 'answer');
    for (const block of turn.message.split(/\n\s*\n/)) {
      const lines = block.split('\n');
      const title = lines[0]?.match(/^#{1,6}\s+(.+)$/)?.[1];
      const collapsible = ['확인한 답변', '답변이 남은 항목', '안내 근거'].includes(title);
      const section = collapsible ? node('details', '') : node('section', '');
      for (const [index, line] of lines.entries()) {
        const heading = line.match(/^#{1,6}\s+(.+)$/);
        if (title === '안내 근거' && /^https:\/\/(?:www\.aad\.org|www\.fda\.gov)\/[a-z0-9/-]+$/.test(line)) {
          const link=node('a',line.includes('www.fda.gov')?'미국 FDA 향료 안내':'미국피부과학회 안내');link.href=line;link.target='_blank';link.rel='noopener noreferrer';
          const p=node('p','');p.append(link);section.append(p);
        } else section.append(node(collapsible && index === 0 ? 'summary' : heading ? 'h3' : 'p', heading ? heading[1] : line));
      }
      answer.append(section);
    }
    content.append(answer);
    if (turn.evidence_refs.length) {
      const d = node('details',''); d.append(node('summary','근거 보기'));
      const list = node('ul',''); for (const ref of turn.evidence_refs) list.append(node('li',`[${ref}]`,'citation-badge'));
      d.append(list); content.append(d);
    }
    if (turn.trace?.slm_fallback_used) content.append(node('p','확인한 답변과 점검 규칙으로 정리한 결과예요.', 'muted'));
    content.append(button('오늘의 아침 추천 미리보기', () => showDaily(turn.request_id)));
    content.append(button('새 점검 시작', showCatalog, true));
    if(turn.status==='completed'){
      const approve=button('기준 루틴 변경안 승인 (로컬 프리뷰 반영)',()=>{
        approve.disabled=true;showApproval(content,turn.request_id);
      });content.append(approve);
    }
  }
}
async function run(action) {
  exitMirror();
  if (client.busy) return;
  content.querySelectorAll('button').forEach(b => {b.disabled = true;});
  content.setAttribute('aria-busy', 'true'); status.textContent = '답변을 확인하고 있어요.';
  try { const turn = await action(); status.textContent = ''; if(!mirrorMode)render(turn); }
  catch {
    if(mirrorMode)return;
    content.replaceChildren(); heading('점검을 이어가지 못했어요');
    content.append(node('p','응답을 확인할 수 없어 같은 답을 다시 보내지 않았어요. 서버 연결을 확인한 뒤 새 점검을 시작해 주세요.'));
    content.append(button('새 점검 시작', showCatalog, true));
    status.textContent = '연결 또는 응답을 확인해 주세요.';
  } finally { content.removeAttribute('aria-busy'); }
}
async function connect() {
  content.replaceChildren();
  try {
    const response = await fetch('/health', {signal:AbortSignal.timeout(10000)});
    const health = await response.json();
    if (!response.ok || health.mode !== 'development_preview' || health.production_enabled !== false || health.persistence !== 'none') throw Error('incompatible_server');
    if(mirrorMode)return;
    status.textContent = '';
    document.querySelector('#provider').textContent = health.slm_configured ? '모델 연결이 설정된 서버입니다. 실제 생성·대체 안내 여부는 결과에서 확인할 수 있어요.' : '현재는 모델 호출 없이 확인한 답변과 점검 규칙으로 결과를 정리합니다.';
    const params = new URLSearchParams(location.search);
    if (params.get('daily') === 'connected') {
      history.replaceState(null, '', '/');
      await showDaily(null);
    } else if (params.get('mode') === 'daily') {
      await showDailyPresets();
    } else showCatalog();
  } catch {
    if(mirrorMode)return;
    status.textContent = '미리보기 서버에 연결하지 못했어요.';
    content.append(button('연결 다시 확인', connect));
  }
}

async function showDaily(requestId, forceRefresh = false, preloadedDaily = null) {
  exitMirror();
  content.replaceChildren();
  heading('오늘의 아침 추천 미리보기');
  content.setAttribute('aria-busy', 'true');
  status.textContent = '날씨와 일정을 확인하고 있어요.';
  try {
    const [dailyBody, auth] = await Promise.all([
      preloadedDaily ? Promise.resolve(preloadedDaily) : dailyJson('/preview/daily/recommendation', {method:'POST', body:{
        ...(requestId ? {request_id:requestId} : {}), force_refresh:forceRefresh,
      }}),
      dailyJson('/preview/auth/google/status'),
    ]);
    const daily = readDaily(dailyBody);
    if(mirrorMode)return; // Never append a late Daily/calendar response to an output-only mirror.
    const id = daily.recommendation.request_id;
    status.textContent = '';
    const widgets = node('div', '', 'daily-widgets');
    const weather = node('section', '', 'daily-card');
    weather.append(node('h3', '오늘의 날씨'));
    const w = daily.weather;
    if (w.status === 'known') {
      weather.append(node('p', `${w.temperature_c}°C · 습도 ${w.humidity_pct}%`),
        node('p', `최고 UV ${w.uv_index_max} · 강수 확률 ${w.precipitation_probability}%`));
      if (w.change_badges?.length) {
        const badgeList = node('div', '', 'badge-list');
        for (const badge of w.change_badges) badgeList.append(node('span', badge, 'weather-badge'));
        weather.append(badgeList);
      }
      const deltaParts = [];
      if (typeof w.temp_delta_c === 'number') deltaParts.push(`기온 ${w.temp_delta_c >= 0 ? '+' : ''}${w.temp_delta_c}°C`);
      if (typeof w.humidity_delta_pct === 'number') deltaParts.push(`습도 ${w.humidity_delta_pct >= 0 ? '+' : ''}${w.humidity_delta_pct}%p`);
      if (typeof w.uv_delta === 'number') deltaParts.push(`UV ${w.uv_delta >= 0 ? '+' : ''}${w.uv_delta}`);
      if (deltaParts.length) weather.append(node('p', `어제 대비 · ${deltaParts.join(' · ')}`, 'muted'));
    } else weather.append(node('p', '날씨를 가져오지 못했어요. 미확인 상태로 안내해요.'));
    const source = node('a', 'Open-Meteo');
    source.href = 'https://open-meteo.com/'; source.target = '_blank'; source.rel = 'noopener noreferrer';
    weather.append(source);
    const calendar = node('section', '', 'daily-card');
    calendar.append(node('h3', '오늘의 일정'));
    if (daily.calendar.source === 'synthetic_calendar')
      calendar.append(node('p', '합성 예시 일정', 'muted'));
    if (auth.connected) calendar.append(textButton('Google Calendar 연결 해제', () => dailyAction(async () => {
      await dailyJson('/preview/auth/google/disconnect', {method:'POST'});
      await showDaily(id, true);
    })));
    else if (auth.configured) calendar.append(textButton('Google Calendar 연결', () => {
      location.assign('/preview/auth/google/login');
    }));
    else calendar.append(node('p', 'Google 연결 설정 후 실제 일정을 확인할 수 있어요.', 'muted'));
    if (daily.calendar.status === 'unknown') calendar.append(node('p', '일정을 확인할 수 없어요.'));
    else if (!daily.calendar.events.length) calendar.append(node('p', '표시할 일정이 없어요.'));
    for (const event of daily.calendar.events) {
      const start = new Date(event.start);
      const end = new Date(event.end);
      const format = {hour:'2-digit',minute:'2-digit',timeZone:'Asia/Seoul'};
      calendar.append(node('p', `${start.toLocaleTimeString('ko-KR',format)}–${end.toLocaleTimeString('ko-KR',format)} · ${event.title}`));
    }
    const hint = daily.calendar_hint;
    const windowLabels = {morning:'오전',afternoon:'오후',evening:'저녁',multiple:'여러 시간대',unknown:'시간대 미확인'};
    const activityLabels = {exercise:'운동',outdoor:'야외 활동',extended_outing:'장시간 외출',unknown:'미확인'};
    calendar.append(node('p', `모델에 전달한 추정 신호 · ${windowLabels[hint.outdoor_window]} · ${activityLabels[hint.activity_hint]}`, 'hint'));
    widgets.append(weather, calendar);
    content.append(widgets, node('h3', '확인한 기존 루틴'));
    const routine = node('ol', '', 'routine-summary');
    for (const use of daily.routine) routine.append(node('li', use.name + ' · ' +
      ({morning:'아침',evening:'저녁',both:'아침·저녁'}[use.schedule] ?? use.schedule)));
    content.append(routine);
    const result = daily.recommendation;
    if (result.status !== 'held' && daily.timeline?.length) {
      content.append(node('h3', '오늘의 Proactive 타임라인'));
      const timeline = node('div', '', 'proactive-timeline');
      for (const moment of daily.timeline) {
        const card = node('section', '', 'timeline-item');
        card.append(
          node('p', moment.time_label, 'timeline-time'),
          node('p', moment.title, 'timeline-title'),
          node('p', moment.summary, 'muted'),
        );
        timeline.append(card);
      }
      content.append(timeline);
    }
    content.append(node('h3', result.status === 'held' ? '추천을 보류했어요' : '오늘의 참고 추천'));
    if (result.status === 'held') content.append(node('p', result.hold_reason ?? '안전 확인이 필요해요.', 'hold'));
    content.append(node('div', result.message, 'answer'));
    content.append(node('p', daily.cache_hit ? '임시 보관한 오늘의 추천이에요.' :
      '오늘의 맥락으로 새로 작성했어요.', 'muted'));
    if (result.trace?.slm_fallback_used)
      content.append(node('p', '규칙 기반 대체 안내로 표시했어요.', 'muted'));
    const refs = node('details', '');
    refs.append(node('summary', '근거 보기'));
    for (const ref of result.evidence_refs) refs.append(node('p', ref));
    content.append(refs);
    if (daily.slm_debug) {
      const dbg = daily.slm_debug;
      const panel = node('details', '', 'daily-card');
      panel.append(node('summary', 'SLM 입출력 확인 (앞단 Solution SLM → Daily SLM 입력)'));
      panel.append(node('h4', '1. 앞단 Solution SLM 반환값'));
      panel.append(node('p', `상태: ${dbg.prior_solution_status ?? '없음'}`, 'muted'));
      panel.append(node('pre', dbg.prior_solution_message ?? '(앞단 Solution SLM 안내 없음 — hold 또는 미생성)', 'debug-pre'));
      panel.append(node('h4', '2. Daily SLM 실행 메타'));
      panel.append(node('p', `mode: ${dbg.daily_slm_mode} · fallback: ${Boolean(result.trace?.slm_fallback_used)} · guardrail_flags: ${JSON.stringify(result.trace?.guardrail_flags ?? [])}`, 'muted'));
      if (dbg.rag_chunk_refs?.length) {
        panel.append(node('p', `RAG 검색 문헌(${dbg.rag_chunk_refs.length}): ${dbg.rag_chunk_refs.join(', ')}`, 'muted'));
      }
      panel.append(node('h4', '3. Daily SLM에 주입된 confirmed_observations'));
      panel.append(node('pre', JSON.stringify(dbg.daily_observations, null, 2), 'debug-pre'));
      panel.append(node('h4', '4. Daily SLM에 주입된 product_evidence'));
      panel.append(node('pre', JSON.stringify(dbg.daily_product_evidence, null, 2), 'debug-pre'));
      content.append(panel);
    }
    content.append(button('오늘의 추천 새로고침', () => showDaily(id, true)),
      textButton('다른 프리셋 테스트', showDailyPresets),
      textButton('임시 추천 삭제', () => dailyAction(async () => {
        await dailyJson('/preview/daily/cache', {method:'DELETE'});
        content.replaceChildren();
        heading('임시 추천을 삭제했어요');
        content.append(button('오늘의 추천 다시 보기', () => showDaily(id)),
                       textButton('다른 프리셋 테스트', showDailyPresets),
                       textButton('새 점검 시작', showCatalog));
      })), textButton('새 점검 시작', showCatalog));
  } catch {
    if(mirrorMode)return;
    status.textContent = '일일 추천을 불러오지 못했어요.';
    content.append(node('p', '루틴 점검을 마친 뒤 다시 시도해 주세요.'),
                   textButton('새 점검 시작', showCatalog));
  } finally { content.removeAttribute('aria-busy'); }
}
async function dailyAction(action) {
  const buttons = [...content.querySelectorAll('button')];
  buttons.forEach(b => {b.disabled = true;});
  try { await action(); }
  catch { status.textContent = '요청을 완료하지 못했어요. 연결을 확인한 뒤 다시 시도해 주세요.'; }
  finally { buttons.forEach(b => {b.disabled = false;}); }
}
async function refreshHealth(){
  const badge=document.querySelector('#backend-health');
  try {
    const response=await fetch('/health',{cache:'no-store',signal:AbortSignal.timeout(10000)});
    if(!response.ok)throw Error('health');
    const h=readHealth(await response.json());
    badge.textContent=`${h.backend} · Tier 1 ${h.rag?'연결':'미설정'} · Tier 2 ${h.tier2?'연결':'미설정'} · SLM ${h.slm?'설정됨':'규칙 대체'}`;
    if(h.model)badge.textContent+=` · ${h.model}`;
    if(h.dailyModel && h.dailyModel!==h.model)badge.textContent+=` · Daily: ${h.dailyModel}`;
  } catch {badge.textContent='백엔드 연결 확인 필요';}
}
let mirrorMode=false,mirrorTimer=null,mirrorExpiryTimer=null,mirrorRequest=0;
function exitMirror(){mirrorMode=false;mirrorRequest++;clearInterval(mirrorTimer);clearTimeout(mirrorExpiryTimer);}
async function showMirror(){
  const request=++mirrorRequest;clearTimeout(mirrorExpiryTimer);
  mirrorMode=true;content.replaceChildren();heading('출력 전용 스마트 미러');
  try{
    const m=await mirrorJson(window.PPOPY_PREVIEW_CONFIG || {});
    if(!mirrorMode || request!==mirrorRequest)return;
    if(m.status==='held'){content.append(node('p',m.reason,'hold-banner'));return;}
    if(m.status==='empty'){content.append(node('p','오늘의 루틴 브리핑 대기 중'));return;}
    clearTimeout(mirrorExpiryTimer);
    mirrorExpiryTimer=setTimeout(()=>{if(mirrorMode && request===mirrorRequest){content.replaceChildren();heading('오늘의 루틴 브리핑 대기 중');}},Math.max(0,m.expires-Date.now()));
    content.append(node('p',m.briefing,'answer'));
    if(m.weather?.status==='known')content.append(node('p',`기온 ${m.weather.temperature_c ?? '미확인'}° · 습도 ${m.weather.humidity_pct ?? '미확인'}% · UV ${m.weather.uv_index_max ?? '미확인'}`));
    if(m.weather?.status==='known'){
      const w=m.weather,delta=v=>typeof v==='number'?`${v>0?'+':''}${v}`:'미확인';
      content.append(node('p',`전일 대비 기온 ${delta(w.temp_delta_c)}° · 습도 ${delta(w.humidity_delta_pct)}%p`));
      for(const badge of w.change_badges || [])content.append(node('span',badge,'provider-badge'));
    }
    const windowLabels={morning:'오전 야외 일정',afternoon:'오후 야외 일정',evening:'저녁 야외 일정',multiple:'여러 시간대 야외 일정'};
    const activityLabels={outdoor:'야외 활동',exercise:'운동',extended_outing:'긴 외출'};
    if(m.schedule?.status==='known')for(const label of [windowLabels[m.schedule.outdoor_window],activityLabels[m.schedule.activity_hint]])if(label)content.append(node('p',label,'provider-badge'));
    for(const t of m.timeline || []){
      const card=node('section','','daily-card');card.append(node('h3',t.time_label),node('p',t.title),node('p',t.summary));content.append(card);
    }
    for(const r of m.routine || [])content.append(node('p',`${r.name} · ${r.schedule} · ${r.order}`));
    for(const ref of m.refs || [])content.append(node('p',`[${ref}]`,'citation-badge'));
  }catch{if(mirrorMode && request===mirrorRequest){content.replaceChildren();heading('미러 연결을 확인해 주세요');}}
}
document.querySelector('#mirror-toggle').addEventListener('click',()=>{
  if(mirrorMode){exitMirror();connect();}
  else{showMirror();mirrorTimer=setInterval(()=>{if(mirrorMode)showMirror();},600000);}
});
document.querySelector('#ios-bridge-check').addEventListener('click',()=>run(async()=>{
  mirrorMode=false;clearInterval(mirrorTimer);
  selectedGoal=null;selectedProducts=[]; // Do not label iOS output with the previous browser routine.
  const response=await dailyJson('/preview/ios-bridge/sample');
  return client.send(response,'/preview/ios-bridge/turn');
}));
refreshHealth();setInterval(refreshHealth,30000);connect();
