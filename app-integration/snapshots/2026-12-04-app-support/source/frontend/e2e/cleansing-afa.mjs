// Run against a fresh, disposable loopback development server (see docs/afa).
import {chromium} from 'playwright';
import assert from 'node:assert/strict';

const browser = await chromium.launch();
try {
  const page = await browser.newPage({viewport:{width:390,height:844}});
  page.setDefaultTimeout(10000);
  const origin = process.env.PPOPY_AFA_TEST_ORIGIN ?? 'http://127.0.0.1:62010';
  if(new URL(origin).hostname!=='127.0.0.1')throw Error('Loopback only');
  async function showMethods(){
    const el=page.getByText('개별 사용 방법 검증',{exact:true});
    await el.waitFor();
    if(!await el.evaluate(e=>e.parentElement.open))await el.click();
  }
  await page.route('**/*', route=>new URL(route.request().url()).origin===origin ? route.continue() : route.abort());
  const button = name=>page.getByRole('button',{name,exact:true});
  const panel = page.getByRole('region',{name:'세안 방법 점검'});
  async function enter(account) {
    await page.goto(origin+'/kb-app-development.html');
    await button('개발 계정 '+account).click();
    await button('테스트 화면 보기').waitFor();
  }
  async function openRoutine() {
    await button('테스트 화면 보기').click();
    await button('현재 상태로 루틴 점검').click();
    await page.getByRole('heading',{name:'평소 루틴부터 확인해요'}).waitFor();
  }
  await enter('A');
  const setup = page.waitForResponse(r=>r.url().endsWith('/portfolio/save') && r.ok());
  await button('빈 계정에 실제 제품 3종 검토 목록 불러오기').click();
  await setup;
  await page.waitForFunction(()=>!document.querySelector('aside button').disabled);
  await openRoutine();
  await button('표시된 루틴이 평소 사용과 같아요').click();
  await showMethods();
  const open = button('저장된 답으로 세안 점검 열기');
  await open.click();
  await button('강하게').click();
  await button('둘 다 없어요').click();
  await panel.getByText('세안할 때 강하게 문지르는 힘을 줄여 보세요.').waitFor();
  await panel.getByText('세안 답변 수정').click();
  await panel.getByLabel('이 세안에서 문지르는 정도는 어떤가요?').selectOption('gentle');
  await button('여기까지 답하고 마치기').click();
  await panel.getByText('요청하신 대로 질문을 마쳤어요.').waitFor();
  await enter('B'); await openRoutine();
  assert.equal(await panel.count(),0);
  await enter('A'); await openRoutine(); await showMethods(); await open.click();
  await button('질문 이어가기').click();
  await button('강하게 비벼 닦아요').click();
  const recommendation = '물기를 닦을 때 비비는 대신 가볍게 눌러 닦아 보세요.';
  await panel.getByText(recommendation).waitFor();
  await enter('A'); await openRoutine(); await showMethods(); await open.click();
  await panel.getByText(recommendation).waitFor();
  const chooseTopic = async (key,label)=>{
    await page.getByLabel('점검할 사용 방법').selectOption(key);
    await button('저장된 답으로 '+label+' 점검 열기').click();
    return page.getByRole('region',{name:label+' 점검'});
  };
  let method = await chooseTopic('moisture_timing','세안 후 보습 시점');
  await method.getByRole('button',{name:'완전히 마를 때까지 기다린 뒤',exact:true}).click();
  await method.getByRole('button',{name:'건조함이 계속 남아요',exact:true}).click();
  await method.getByRole('button',{name:'둘 다 없어요',exact:true}).click();
  await method.getByText(/완전히 마를 때까지 기다리지 말고/).waitFor();
  method = await chooseTopic('moisture_comfort','보습감과 사용량');
  await method.getByRole('button',{name:'건조해도 모든 제품을 무조건 줄임',exact:true}).click();
  await method.getByText(/보습제까지 무조건 줄이기보다/).waitFor();
  await method.getByText('보습감과 사용량 답변 수정').click();
  await method.getByLabel('이 부위의 건조함은 어떤가요?').selectOption('none');
  await method.getByRole('button',{name:'따가움이 계속돼요',exact:true}).click();
  await method.getByText('현재 불편감이나 개별 지시를 먼저 확인해 주세요.').waitFor();
  method = await chooseTopic('moisture_timing','세안 후 보습 시점');
  await method.getByText('현재 불편감이나 개별 지시를 먼저 확인해 주세요.').waitFor();
  method = await chooseTopic('sun_coverage','선크림 도포 부위와 양');
  await method.getByRole('button',{name:'있어요',exact:true}).click();
  await method.getByRole('button',{name:'둘 다 없어요',exact:true}).click();
  await method.getByText(/일부러 빼고 바르는 곳도 제품 사용법에 맞춰/).waitFor();
  method = await chooseTopic('sun_reapply','선크림 덧바르기');
  await method.getByRole('button',{name:'덧바르지 않아요',exact:true}).click();
  await method.getByRole('button',{name:'오래 야외에 있어요',exact:true}).click();
  await method.getByText(/표시된 사용법에 맞춰 선크림을 덧발라/).waitFor();
  await method.getByText('선크림 덧바르기 답변 수정').click();
  await method.getByLabel('이후 선크림을 어떻게 덧바르나요?').selectOption('matched_to_exposure_and_label');
  await method.getByText(/덧바르는 방식을 유지/).waitFor();
  await enter('A'); await openRoutine(); await showMethods();
  method = await chooseTopic('sun_reapply','선크림 덧바르기');
  await method.getByText(/덧바르는 방식을 유지/).waitFor();
  await page.getByLabel('점검할 사용 방법').selectOption('cleansing');
  await open.click();
  await panel.getByText(recommendation).waitFor();
  const calls = [];
  page.on('response', r=>{if(r.url().includes('/afa/')) calls.push(r.status())});
  await page.route('**/api/kb-app/afa/open', route=>route.abort('failed'));
  await open.click();
  await panel.getByRole('alert').waitFor();
  assert.equal(calls.length,0);
  console.log('Chromium 390px: all five reviews across cleansing, moisturizer and sunscreen, shared answers and safety, corrections, stop/resume, account isolation, refresh and network error passed.');
} finally {
  await browser.close();
}
