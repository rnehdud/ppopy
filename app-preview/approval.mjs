/** UI-only form: the backend owns revisions, validation, diff, and baseline mutation. */
import {routineJson,readRoutineApproval} from './client.mjs';

const node=(tag,text='')=>{const el=document.createElement(tag);el.textContent=text;return el;};
const labels={keep:'유지',update:'직접 수정',pause:'일시 중지',remove:'제외',morning:'아침',evening:'저녁',both:'아침·저녁'};
function select(values,initial){
  const el=node('select');
  if(!values.includes(initial)){const option=node('option','미확인');option.value='';el.append(option);}
  for(const value of values){const option=node('option',labels[value]||value);option.value=value;el.append(option);}
  el.value=values.includes(initial)?initial:'';return el;
}

export async function showApproval(target, requestId){
  const box=node('section');box.className='approval-panel';target.append(box);
  box.append(node('h3','기준 루틴 변경안 · 로컬 프리뷰'),node('p','모델이 만든 자동 패치가 아닙니다. 원하는 변경을 직접 선택하고 차이를 확인한 뒤 명시적으로 승인해 주세요.'));
  const state=node('p','기준 루틴 불러오는 중');state.setAttribute('role','status');box.append(state);
  try{
    const proposal=await routineJson('/preview/routine/proposal?'+new URLSearchParams({request_id:requestId}));
    state.textContent=`기준 revision ${proposal.expected_revision} · AWS 운영 DB에는 저장되지 않음 (saved=false)`;
    const form=node('form'), rows=[];
    for(const row of proposal.routine){
      const fieldset=node('fieldset');fieldset.append(node('legend',row.name));
      const action=select(proposal.allowed_actions,'keep'),schedule=select(proposal.schedules,row.schedule),frequency=select(proposal.frequencies,row.frequency);
      for(const [text,input] of [['변경 종류',action],['시간대',schedule],['빈도 (regular/occasional 또는 주당 일수)',frequency]]){
        const label=node('label',text);label.append(input);fieldset.append(label);
      }
      form.append(fieldset);rows.push({row,action,schedule,frequency});
    }
    const preview=node('button','Before / After 변경안 미리보기');preview.type='submit';form.append(preview);box.append(form);
    const diffBox=node('div');box.append(diffBox);
    form.addEventListener('change',()=>diffBox.replaceChildren());
    form.addEventListener('submit',async event=>{
      event.preventDefault();diffBox.replaceChildren();
      const payload={request_id:requestId,expected_revision:proposal.expected_revision,
        approved_changes:rows.map(({row,action,schedule,frequency})=>({row_id:row.row_id,
          product_id:row.product_id,action:action.value,...(action.value==='update'?{
            ...(schedule.value?{schedule:schedule.value}:{}),...(frequency.value?{frequency:frequency.value}:{})}:{} )}))};
      form.querySelectorAll('select,button').forEach(el=>{el.disabled=true;});
      try{
        const result=await routineJson('/preview/routine/proposal',payload);
        diffBox.append(node('h4','Before / After Diff'),node('pre',JSON.stringify(result.routine_diff,null,2)));
        const approve=node('button','기준 루틴 변경안 승인 (로컬 프리뷰 반영)');approve.type='button';diffBox.append(approve);
        approve.addEventListener('click',async()=>{
          approve.disabled=true;form.querySelectorAll('select,button').forEach(el=>{el.disabled=true;});
          try{
            const applied=readRoutineApproval(await routineJson('/preview/routine/approve',{...payload,explicit_user_approval:true}));
            diffBox.replaceChildren(node('h4',`로컬 프리뷰 반영 완료 · revision ${applied.next_revision}`),
              node('p','AWS 운영 DB에는 저장되지 않음 (saved=false, persisted_to_db=false)'),
              node('h4','갱신된 로컬 기준 루틴'),node('pre',JSON.stringify(applied.updated_routine,null,2)),
              node('h4','aws_handoff_payload · 미전송'),node('pre',JSON.stringify(applied.aws_handoff_payload,null,2)));
            state.textContent='이 화면은 인메모리 프리뷰입니다. AWS 저장·재점검은 수행하지 않았습니다.';
          }catch(error){state.textContent=error.message==='routine_conflict'?'루틴 revision 또는 상담 상태가 바뀌었어요. 새 점검 후 다시 확인해 주세요.':'승인하지 못했어요. 자동 재전송하지 않습니다.';}
        },{once:true});
      }catch(error){state.textContent=error.message==='routine_conflict'?'변경 전 revision이 일치하지 않아요. 새 점검이 필요합니다.':'변경안을 확인하지 못했어요.';}
      finally{form.querySelectorAll('select,button').forEach(el=>{el.disabled=false;});}
    });
  }catch{state.textContent='완료된 상담의 기준 루틴만 승인할 수 있어요. 새 점검 후 다시 시도해 주세요.';}
}
