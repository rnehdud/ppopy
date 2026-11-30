import {PreviewClient, choiceLabel} from './client.mjs';
const client = new PreviewClient();
const content = document.querySelector('#content');
const status = document.querySelector('#status');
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
function render(turn) {
  content.replaceChildren();
  if (turn.status === 'awaiting_user') {
    const q = turn.questions[0]; heading(q.text);
    const choices = node('div', '', 'choices');
    for (const c of q.choices) choices.append(button(choiceLabel(q,c), () => run(() => client.answer(c.id))));
    content.append(choices);
  } else {
    heading(turn.status === 'held' ? '추가 확인이 필요해요' : '확인한 내용의 안내');
    if (turn.hold_reason) content.append(node('p', turn.hold_reason.replace('(USER_REQUEST)', '(현재 답으로 마침)'), 'hold'));
    // Text only: model content must not create HTML, links or executable markup.
    const answer = node('div', '', 'answer');
    for (const block of turn.message.split(/\n\s*\n/)) {
      for (const line of block.split('\n')) {
        const heading = line.match(/^#{1,6}\s+(.+)$/);
        answer.append(node(heading ? 'h3' : 'p', heading ? heading[1] : line));
      }
    }
    content.append(answer);
    if (turn.evidence_refs.length) {
      const d = node('details',''); d.append(node('summary','근거 보기'));
      const list = node('ul',''); for (const ref of turn.evidence_refs) list.append(node('li',ref));
      d.append(list); content.append(d);
    }
    if (turn.trace?.slm_fallback_used) content.append(node('p','모델 생성 대신 기본 안내가 표시됐어요.', 'muted'));
    content.append(button('새 점검 시작', () => run(() => client.start()), true));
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
    content.append(button('새 점검 시작', () => run(() => client.start()), true));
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
    document.querySelector('#provider').textContent = health.slm_configured ? '모델 연결이 설정된 서버입니다. 실제 생성·대체 안내 여부는 결과에서 확인할 수 있어요.' : '현재는 모델 호출 없이 기본 안내를 사용합니다.';
    content.append(button('가상 루틴 점검 시작', () => run(() => client.start()), true));
  } catch {
    status.textContent = '미리보기 서버에 연결하지 못했어요.';
    content.append(button('연결 다시 확인', connect));
  }
}
connect();
