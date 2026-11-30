import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readTurn, choiceRequest, PreviewClient, choiceLabel} from './client.mjs';
const turn = {schema_version:'v3.0',request_id:'synthetic-1',mode:'development_preview',production_enabled:false,saved:false,requires_approval:true,status:'awaiting_user',message:'',evidence_refs:[],questions:[{id:'row~morning|context.product_discomfort',text:'가상 질문',turn_index:3,choices:[{id:'unknown',label:'잘 모르겠어요'},{id:'stop',label:'마치기'}]}]};
test('scoped question and unknown ID reach v3 intact, with no extra state',()=>{
  assert.deepEqual(choiceRequest(turn,'unknown'),{schema_version:'v3.0',deployment_context:'synthetic_test',request_id:'synthetic-1',choice_selection:{turn_index:3,question_id:turn.questions[0].id,choice_id:'unknown'}});
  assert.equal(choiceRequest(turn,'stop').choice_selection.question_id,'afa.stop');
  assert.throws(()=>choiceRequest(turn,'invented'));
});
test('reject wrong session, production, saved, plan and malformed choices',()=>{
  for(const change of [{request_id:'other'},{production_enabled:true},{saved:true},{recommendation_plan:{}},{questions:[]},{questions:[{...turn.questions[0],turn_index:0}]},{questions:[{...turn.questions[0],choices:[{id:123,label:'x'}]}]}]) assert.throws(()=>readTurn({...turn,...change},'synthetic-1'));
});
test('terminal states require no remaining question, and keep hold distinct',()=>{
  for(const status of ['completed','held']) {
    const result = {...turn,status,questions:[],message:'안내',hold_reason:status==='held'?'미확인':null};
    assert.equal(readTurn(result,'synthetic-1').status,status);
    assert.throws(()=>readTurn({...result,questions:turn.questions},'synthetic-1'));
  }
});
test('only one in-flight request and no replay after unknown outcome',async()=>{
  let reject, calls=0;
  const client=new PreviewClient(()=>{calls++;return new Promise((_,r)=>{reject=r;});},()=>turn.request_id);
  const pending=client.start();
  await assert.rejects(client.start(),/busy/);
  reject(Error('offline'));await assert.rejects(pending);
  await assert.rejects(client.answer('unknown'),/inactive_choice/);
  assert.equal(calls,1);
});
test('HTTP failure hides raw errors and restart uses a new session',async()=>{
  let i=0;const bodies=[];
  const client=new PreviewClient(async(url,options)=>{
    bodies.push(JSON.parse(options.body));
    return {ok:false,status:400,json:()=>{throw Error('raw private error must not be read');}};
  },()=>`synthetic-${++i}`);
  await assert.rejects(client.start(),/http_400/);
  await assert.rejects(client.start(),/http_400/);
  assert.notEqual(bodies[0].request_id,bodies[1].request_id);
});
test('all actual HTTP fixture traces satisfy the browser response reader',async()=>{
  const {readdir,readFile}=await import('node:fs/promises');
  const dir=new URL('../outputs/control-plane-compatible/',import.meta.url);
  const files=(await readdir(dir)).filter(f=>f.startsWith('virtual_user_')&&f.endsWith('.json'));
  assert.equal(files.length,3);
  for(const file of files) for(const response of JSON.parse(await readFile(new URL(file,dir)))) readTurn(response,response.request_id);
});

test('discomfort yes/no changes only display copy, not answer IDs',()=>{
  const q=turn.questions[0];
  assert.equal(choiceLabel(q,{id:'ordinary',label:'없어요'}),'아니오');
  assert.equal(choiceLabel(q,{id:'exception',label:'있어요'}),'예');
  assert.equal(choiceLabel(q,{id:'unknown',label:'잘 모르겠어요'}),'잘 모르겠어요');
  assert.equal(choiceLabel({...q,id:'other|field'},{id:'ordinary',label:'없어요'}),'없어요');
});
