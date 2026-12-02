import {project,projectCalendar,settings,getLatest,getCalendar,slots,slotNames} from './model.mjs';

const byId = id => document.getElementById(id);
function el(tag, cls, value) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (value !== undefined) node.textContent = value;
  return node;
}
const main = byId('display');
const weatherBox = byId('weather');
const calendarBox = byId('calendar');
let current = null;
// Optional ignored, local deployment config. No credentials are stored in a URL/storage.
let localConfig = {};
try { localConfig = (await import('./config.local.mjs')).default; } catch { /* defaults */ }
const config = settings(localConfig);
const params = new URLSearchParams(location.search);
const demo = params.get('demo');
const isDemo = ['ready','held','empty'].includes(demo);
const isDev = isDemo || params.get('dev') === '1';
byId('demo-controls').hidden = !isDev;
byId('refresh').hidden = !isDev;

function formatTimeRange(startIso, endIso) {
  const start = new Date(startIso);
  const end = new Date(endIso);
  const seoulOpts = {timeZone:'Asia/Seoul',hour:'2-digit',minute:'2-digit',hour12:false};
  const sTime = start.toLocaleTimeString('ko-KR', seoulOpts);
  const eTime = end.toLocaleTimeString('ko-KR', seoulOpts);
  const diffHours = (end.getTime() - start.getTime()) / 3600000;
  if (sTime === '00:00' && eTime === '00:00' && diffHours >= 23 && Math.round(diffHours) % 24 === 0) {
    return '종일';
  }
  return `${sTime} – ${eTime}`;
}

function drawCalendar(view) {
  calendarBox.replaceChildren();
  const head = el('div','calendar-head');
  const titleWrap = el('div','calendar-title');
  titleWrap.append(el('div','eyebrow','GOOGLE CALENDAR · 오늘 일정'));
  if (view.date) titleWrap.append(el('span','calendar-date',view.date));
  head.append(titleWrap);

  const isLiveGoogle = view.source === 'google_calendar' && view.status === 'known';
  const badgeText = view.status === 'error' ? '일정 조회 실패'
    : isLiveGoogle ? `Google Calendar 연동 · ${view.events.length + view.extraCount}건`
    : view.source === 'synthetic_calendar' && view.status === 'known' ? `합성 일정 · ${view.events.length + view.extraCount}건`
    : view.connected ? '토큰 만료 또는 조회 실패' : 'Google Calendar 미연동';
  const badgeCls = (isLiveGoogle || (view.source === 'synthetic_calendar' && view.status === 'known'))
    ? 'calendar-status' : 'calendar-status warn';
  head.append(el('span',badgeCls,badgeText));
  calendarBox.append(head);

  if (view.status !== 'known') {
    const msg = view.status === 'error' ? '캘린더 API 연결을 확인해 주세요.'
      : view.connected ? '오늘 일정을 불러오지 못했어요. OAuth 연결을 확인해 주세요.'
      : 'Google Calendar가 아직 연결되지 않았어요.';
    calendarBox.append(el('p','calendar-empty',msg));
    return;
  }
  if (!view.events.length) {
    calendarBox.append(el('p','calendar-empty','오늘 등록된 일정이 없어요.'));
    return;
  }
  const list = el('ul','calendar-list');
  view.events.forEach(ev => {
    const item = el('li','calendar-item');
    item.append(el('span','cal-time',formatTimeRange(ev.start, ev.end)), el('span','cal-name',ev.title));
    list.append(item);
  });
  calendarBox.append(list);
  if (view.extraCount > 0) {
    calendarBox.append(el('p','calendar-empty',`외 ${view.extraCount}개 일정이 더 있어요.`));
  }
}

function draw(view) {
  current = view;
  // Clear ALL prior content before rendering any status, including errors.
  main.replaceChildren(); weatherBox.replaceChildren(); byId('updated').textContent = '';
  main.dataset.status = view.status;
  if (view.status !== 'ready') {
    const box = el('section',view.status === 'held' ? 'waiting hold' : 'waiting');
    box.append(el('div','eyebrow',view.status === 'held' ? 'SAFETY HOLD · 안전 확인' : 'DAILY ROUTINE'));
    box.append(el('h1','',view.status === 'held' ? view.reason : view.status === 'error' ? '브리핑 연결을 확인해 주세요' : '오늘의 루틴 브리핑 대기 중'));
    box.append(el('p','',view.status === 'held' ? '추천 내용은 표시하지 않아요. 앱에서 확인해 주세요.' : view.status === 'error' ? view.reason : '오늘의 안내가 준비되면 이곳에 표시돼요.'));
    main.append(box); return;
  }
  if (view.weather) {
    const w = view.weather, fmt = (v,u) => v === null ? '미확인' : `${v}${u}`;
    const delta = (v,u) => v === null ? '미확인' : `${v>0?'+':''}${v}${u}`;
    weatherBox.append(el('div','weather-main',`${fmt(w.temperature,'°')}  ·  습도 ${fmt(w.humidity,'%')}`),
      el('p','weather-detail',`최대 UV ${fmt(w.uv,'')} · 전일 대비 ${delta(w.tempDelta,'°')} / 습도 ${delta(w.humidityDelta,'%p')}`));
    const badges=el('div','badges');w.badges.forEach(v=>badges.append(el('span','badge',v)));weatherBox.append(badges);
  } else weatherBox.append(el('p','weather-detail','날씨 정보 미확인'));
  const briefing = el('section','briefing');
  briefing.append(el('div','eyebrow','TODAY’S BRIEFING · 오늘의 참고 안내'));
  // Text-only section formatting: preserve content without interpreting HTML/Markdown links.
  const parts = (view.briefing || '오늘의 안내가 준비되었어요. 앱에서 자세히 확인해 주세요.').split(/^###\s+.+$/m).map(v=>v.trim()).filter(Boolean);
  briefing.append(el('h1','',parts[0] || '앱에서 오늘의 안내를 확인해 주세요.'));
  const details=el('div','briefing-details');parts.slice(1).forEach(v=>details.append(el('p','',v)));briefing.append(details);
  const badges = el('div','badges');view.schedule.forEach(v=>badges.append(el('span','badge',v)));briefing.append(badges);main.append(briefing);
  const timeline = el('section','timeline');timeline.setAttribute('aria-label','하루 타임라인');
  slots.forEach(slot=>{
    const items = view.timeline.filter(v=>v.slot===slot), card=el('article','card');
    card.append(el('div','slot',slotNames[slot]));
    if (!items.length) card.append(el('h2','','별도 안내 없음'),el('p','','앱에서 확인한 루틴을 참고해 주세요.'));
    items.forEach(v=>card.append(el('small','',v.label),el('h2','',v.title),el('p','',v.summary)));timeline.append(card);
  });
  view.timeline.filter(v=>v.slot==='pre_event').forEach(v=>{
    const card=el('article','card event');
    card.append(el('div','slot',v.label || '활동 전'),el('h2','',v.title),el('p','',v.summary));timeline.append(card);
  });main.append(timeline);
  const routine=el('section','routine'),head=el('div','routine-head');
  head.append(el('h2','','현재 확정 루틴'),el('span','','변경·승인은 앱에서만 가능해요'));routine.append(head);
  const list=el('ol','routine-list');
  [...view.routine].sort((a,b)=>(a.order??999)-(b.order??999)).forEach(v=>{
    const item=el('li','',v.name);item.append(el('small','',`${v.schedule} · ${v.order===null?'순서 미확인':`${v.order}번째`}`));list.append(item);
  });routine.append(list);main.append(routine);
  if(view.refs.length) main.append(el('p','refs',`참고 근거 · ${view.refs.join(' · ')}`));
  const date = new Date(view.generated);
  if(Number.isFinite(date.getTime())) byId('updated').textContent=`${date.toLocaleTimeString('ko-KR',{hour:'2-digit',minute:'2-digit'})} 업데이트`;
}

let inFlight = false;
async function refresh() {
  if(inFlight) return;
  inFlight=true;byId('refresh').disabled=true;
  try {
    if (isDemo) {
      const mod = await import('./fixtures.mjs');
      draw(project(mod.fixture(demo),config.userId));
      drawCalendar(projectCalendar(mod.calendarFixture(demo),config.userId));
      byId('connection').textContent='합성 화면 · 실제 데이터 아님';
      return;
    }
    const [latestRes, calRes] = await Promise.allSettled([
      getLatest(config,{signal:AbortSignal.timeout(15000)}),
      getCalendar(config,{signal:AbortSignal.timeout(15000)}),
    ]);
    if (latestRes.status === 'fulfilled') {
      draw(project(latestRes.value,config.userId));
      byId('connection').textContent='미러 API 연결됨';
    } else {
      draw({status:'error',reason:latestRes.reason?.message==='unauthorized'?'인증 설정을 확인해 주세요.':'서버 연결 또는 응답 형식을 확인해 주세요.'});
      byId('connection').textContent='연결 확인 필요';
    }
    if (calRes.status === 'fulfilled') {
      drawCalendar(projectCalendar(calRes.value,config.userId));
    } else {
      drawCalendar({status:'error',source:'google_calendar',configured:false,connected:false,date:'',events:[],extraCount:0});
    }
  } catch(error) {
    draw({status:'error',reason:error.message==='unauthorized'?'인증 설정을 확인해 주세요.':'서버 연결 또는 응답 형식을 확인해 주세요.'});
    drawCalendar({status:'error',source:'google_calendar',configured:false,connected:false,date:'',events:[],extraCount:0});
    byId('connection').textContent='연결 확인 필요';
  } finally {inFlight=false;byId('refresh').disabled=false;}
}
function tick() {
  const now=new Date();
  byId('date').textContent=now.toLocaleDateString('ko-KR',{month:'long',day:'numeric',weekday:'long'});
  byId('clock').textContent=now.toLocaleTimeString('ko-KR',{hour:'2-digit',minute:'2-digit',hour12:false});
  if(current?.status==='ready' && current.expiry<=Date.now()) {draw({status:'empty'});byId('connection').textContent='브리핑 만료 · 새 안내 대기';}
}
byId('refresh').addEventListener('click',refresh);
document.addEventListener('visibilitychange',()=>{if(!document.hidden){tick();refresh();}});
tick();setInterval(tick,1000);setInterval(refresh,config.pollMs);refresh();
