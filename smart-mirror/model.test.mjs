import test from 'node:test';
import assert from 'node:assert/strict';
import {project,settings,getLatest} from './model.mjs';
import {fixture} from './fixtures.mjs';

test('ready preserves pre_event timing and strips debug/raw calendar fields',()=>{
  const raw=fixture('ready');raw.slm_debug={prompt:'PRIVATE'};raw.schedule_signal.title='PRIVATE';
  const v=project(raw,'default');assert.equal(v.timeline[1].slot,'pre_event');
  assert.ok(!JSON.stringify(v).includes('PRIVATE'));assert.equal(v.routine.length,3);
});
test('held drops poisoned briefing, weather, routine and timeline',()=>{
  const raw=fixture('held');const v=project(raw,'default');
  assert.deepEqual(Object.keys(v).sort(),['reason','status']);
  assert.ok(!JSON.stringify(v).includes(raw.briefing_message));
});
test('empty never exposes old cache payload',()=>assert.deepEqual(project(fixture('empty'),'default'),{status:'empty'}));
test('expired or missing expiry clears ready output',()=>{
  const raw=fixture('ready');raw.expires_at=new Date(0).toISOString();
  assert.equal(project(raw,'default').status,'empty');delete raw.expires_at;
  assert.equal(project(raw,'default').status,'empty');
});
test('cross-user and relaxed safety flags fail closed',()=>{
  assert.throws(()=>project(fixture('ready'),'other'));
  for(const [key,value] of Object.entries({mode:'production',output_only:false,saved:true,requires_approval:false,production_enabled:true,status:'unknown'})){
    assert.throws(()=>project({...fixture('ready'),[key]:value},'default'));
  }
});
test('unknown weather and arbitrary calendar enums are not invented',()=>{
  const raw=fixture('ready');raw.weather.status='unknown';raw.schedule_signal.outdoor_window='private event title';
  raw.schedule_signal.activity_hint='person name';const v=project(raw,'default');
  assert.equal(v.weather,null);assert.deepEqual(v.schedule,[]);
});
test('poll interval limited to 5–15 minutes',()=>{
  assert.equal(settings({pollMs:1}).pollMs,300000);assert.equal(settings({pollMs:9e9}).pollMs,900000);
});
test('transport is exclusively GET with optional key header, never key in URL',async()=>{
  let request;await getLatest(settings({userId:'user/a',apiKey:'test-only'}),{fetcher:async(...args)=>{request=args;return {ok:true,json:async()=>({})};}});
  assert.equal(request[0],'/proactive/mirror/latest?user_id=user%2Fa');
  assert.equal(request[1].method,'GET');assert.equal(request[1].headers['X-Ppopy-Proactive-Key'],'test-only');
  assert.equal(request[1].cache,'no-store');assert.equal(request[1].body,undefined);
});
test('401 is distinct from network errors',async()=>{
  await assert.rejects(()=>getLatest(settings(),{fetcher:async()=>({ok:false,status:401})}),/unauthorized/);
});
