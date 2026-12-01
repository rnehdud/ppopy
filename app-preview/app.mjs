import {PreviewClient, choiceLabel, PURPOSES, groupChoices} from './client.mjs';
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
function showCatalog() {
  content.replaceChildren(); status.textContent = '';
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
      const list = node('ul',''); for (const ref of turn.evidence_refs) list.append(node('li',ref));
      d.append(list); content.append(d);
    }
    if (turn.trace?.slm_fallback_used) content.append(node('p','확인한 답변과 점검 규칙으로 정리한 결과예요.', 'muted'));
    content.append(button('새 점검 시작', showCatalog, true));
  }
}
async function run(action) {
  if (client.busy) return;
  content.querySelectorAll('button').forEach(b => {b.disabled = true;});
  content.setAttribute('aria-busy', 'true'); status.textContent = '답변을 확인하고 있어요.';
  try { const turn = await action(); status.textContent = ''; render(turn); }
  catch {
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
    status.textContent = '';
    document.querySelector('#provider').textContent = health.slm_configured ? '모델 연결이 설정된 서버입니다. 실제 생성·대체 안내 여부는 결과에서 확인할 수 있어요.' : '현재는 모델 호출 없이 확인한 답변과 점검 규칙으로 결과를 정리합니다.';
    showCatalog();
  } catch {
    status.textContent = '미리보기 서버에 연결하지 못했어요.';
    content.append(button('연결 다시 확인', connect));
  }
}
connect();
