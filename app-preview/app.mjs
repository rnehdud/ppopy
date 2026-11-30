import {PreviewClient, choiceLabel, PURPOSES, groupChoices} from './client.mjs';
const client = new PreviewClient();
const content = document.querySelector('#content');
const status = document.querySelector('#status');
let selectedGoal = null;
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
  content.replaceChildren(); status.textContent = ''; selectedGoal = null;
  heading('점검 목적을 선택해 주세요');
  const choices = node('div', '', 'choices');
  for (const purpose of PURPOSES) {
    const choice = button(purpose.label, () => {
      selectedGoal = purpose;
      run(() => client.start(purpose.id));
    });
    choice.append(node('span', purpose.description, 'purpose-description'));
    choices.append(choice);
  }
  content.append(choices);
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
      const collapsible = ['확인한 답변', '답변이 남은 항목'].includes(title);
      const section = collapsible ? node('details', '') : node('section', '');
      for (const [index, line] of lines.entries()) {
        const heading = line.match(/^#{1,6}\s+(.+)$/);
        section.append(node(collapsible && index === 0 ? 'summary' : heading ? 'h3' : 'p', heading ? heading[1] : line));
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
    content.append(button('새 점검 시작', showPurposes, true));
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
    content.append(button('새 점검 시작', showPurposes, true));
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
    showPurposes();
  } catch {
    status.textContent = '미리보기 서버에 연결하지 못했어요.';
    content.append(button('연결 다시 확인', connect));
  }
}
connect();
