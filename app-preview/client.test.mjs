import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readTurn, choiceRequest, PreviewClient, choiceLabel, groupChoices, PURPOSES} from './client.mjs';
import {readHealth,readMirror,responseProvider,mirrorJson} from './client.mjs';
import {readRoutineApproval,routineJson} from './client.mjs';

test('approval client rejects persistence/production and keeps revision conflict distinct',async()=>{
  const approved={mode:'development_preview',production_enabled:false,requires_approval:true,
    saved:false,persisted_to_db:false,preview_applied:true,previous_revision:3,next_revision:4,
    routine_diff:[],updated_routine:[],aws_handoff_payload:{expected_revision:3}};
  assert.equal(readRoutineApproval(approved).next_revision,4);
  for(const change of [{saved:true},{persisted_to_db:true},{production_enabled:true},{next_revision:8}])
    assert.throws(()=>readRoutineApproval({...approved,...change}));
  await assert.rejects(()=>routineJson('/preview/routine/approve',{},async()=>({ok:false,status:409})),/routine_conflict/);
});

test('health settings and actual fallback responses remain distinct',()=>{
  assert.equal(readHealth({status:'ok',mode:'development_preview',production_enabled:false,
    inference_backend:'openai',rag_configured:true,rag_tier2_configured:true,slm_configured:true}).tier2,true);
  assert.match(responseProvider({status:'completed',trace:{slm_fallback_used:true}}),/RuleBaselineFallback/);
  assert.throws(()=>readHealth({production_enabled:true}));
  const settings=readHealth({status:'ok',mode:'development_preview',production_enabled:false,
    inference_backend:'openai',rag_configured:true,rag_tier2_configured:true,slm_configured:true,
    slm_model:'solution-epoch1',daily_slm_model:'original-base'});
  assert.equal(settings.model,'solution-epoch1');assert.equal(settings.dailyModel,'original-base');
});
test('mirror hold and empty discard all stale recommendation payloads',()=>{
  const raw={mode:'development_preview',production_enabled:false,output_only:true,saved:false,
    requires_approval:true,user_id:'default',status:'held',hold_reason:'보류',briefing_message:'POISON',
    timeline:[{summary:'POISON'}],slm_debug:{secret:'POISON'}};
  assert.deepEqual(readMirror(raw),{status:'held',reason:'보류'});
  assert.deepEqual(readMirror({...raw,status:'empty'}),{status:'empty'});
  assert.throws(()=>readMirror({...raw,user_id:'other'}));
  assert.deepEqual(readMirror({...raw,status:'ready',expires_at:new Date(0).toISOString()}),{status:'empty'});
});
test('mirror read-only transport sends optional key only in header',async()=>{
  let captured;
  await mirrorJson({apiKey:'test-only',fetcher:async(path,options)=>{
    captured={path,options};return {ok:true,json:async()=>({mode:'development_preview',production_enabled:false,
      output_only:true,saved:false,requires_approval:true,user_id:'default',status:'empty'})};}});
  assert.equal(captured.options.method,'GET');assert.equal(captured.options.headers['X-Ppopy-Proactive-Key'],'test-only');
  assert.ok(!captured.path.includes('test-only'));assert.equal(captured.options.body,undefined);
});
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
  const pending=client.start('review');
  await assert.rejects(client.start('review'),/busy/);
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
  await assert.rejects(client.start('review'),/http_400/);
  await assert.rejects(client.start('review'),/http_400/);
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

test('purpose is required and all four purposes go through the additive start endpoint',async()=>{
  const sent=[];
  const client=new PreviewClient(async(path,options)=>{
    sent.push({path,body:JSON.parse(options.body)});
    return {ok:true,json:async()=>turn};
  },()=>turn.request_id);
  await assert.rejects(client.start(),/purpose_required/);
  await assert.rejects(client.start('made-up'),/purpose_required/);
  assert.equal(sent.length,0);
  for(const p of PURPOSES) await client.start(p.id);
  assert.deepEqual(sent.map(x=>x.body.goal),['review','comfort','combination','detail']);
  assert.ok(sent.every(x=>x.path==='/preview/start'&&!('message' in x.body)&&!('observations' in x.body)));
  await client.answer('unknown');
  assert.equal(sent.at(-1).path,'/v3/turns');
  assert.equal(sent.at(-1).body.choice_selection.choice_id,'unknown');
});
test('drying and dose expose only substantive answers while all original IDs remain available',()=>{
  for(const substantive of [['pat_dry','rubbing_strongly'],['according_to_label','deliberately_minimal']]) {
    const ids=[...substantive,'unknown','declined','skipped','not_applicable','conflicting','stop'];
    const groups=groupChoices({choices:ids.map(id=>({id,label:id}))});
    assert.deepEqual(groups.answers.map(c=>c.id),substantive);
    assert.deepEqual(groups.secondary.map(c=>c.id),['unknown','skipped']);
    assert.deepEqual(groups.other.map(c=>c.id),['declined','not_applicable','conflicting']);
    assert.deepEqual(groups.finish.map(c=>c.id),['stop']);
    assert.deepEqual(Object.values(groups).flat().map(c=>c.id).sort(),ids.sort());
  }
});

test('selected catalog identity, version, schedule and order reach the start adapter',async()=>{
  let sent;
  const client=new PreviewClient(async(path,options)=>{sent={path,body:JSON.parse(options.body)};return {ok:true,json:async()=>turn};},()=>turn.request_id);
  const products=[{product_id:'catalog-toner',version:'a'.repeat(64),schedule:'evening'},
    {product_id:'catalog-cream',version:'b'.repeat(64),schedule:'both'}];
  await client.start('review',products);
  assert.equal(sent.path,'/preview/start');
  assert.deepEqual(sent.body.products,products);
  await client.answer('unknown');
  assert.ok(!('products' in sent.body));
});

test('daily preview rejects persistence and cached safety holds', async () => {
  const {readDaily} = await import('./client.mjs');
  const daily = {
    mode:'development_preview', production_enabled:false, requires_approval:true, saved:false,
    ephemeral_cache:true, persisted_to_routine:false, cache_hit:false, routine_hash:'synthetic',
    routine:[{name:'합성 크림',schedule:'evening'}], weather:{status:'unknown'},
    calendar:{source:'synthetic_calendar',status:'known',events:[]},
    calendar_hint:{source:'calendar_hint',outdoor_window:'unknown',activity_hint:'unknown'},
    recommendation:{...turn,status:'completed',questions:[]},
  };
  assert.equal(readDaily(daily),daily);
  assert.throws(() => readDaily({...daily,persisted_to_routine:true}), /incompatible_daily/);
  assert.throws(() => readDaily({...daily,recommendation:{...daily.recommendation,status:'held'},cache_hit:true}),
    /incompatible_daily/);
  assert.throws(() => readDaily({...daily,calendar_hint:{...daily.calendar_hint,activity_hint:'피부과 방문'}}),
    /incompatible_daily/);
});
