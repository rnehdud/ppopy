import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {currentWeatherRegion,nearestWeatherRegion} from './weather-location.mjs';
import {PreviewClient} from './client.mjs';
const stations=JSON.parse(await readFile(new URL('./weather-regions.json',import.meta.url)));
const now=Date.now();
const coords={latitude:35.18,longitude:129.08,accuracy:500};
function options(state='granted',overrides={}){
 const calls={position:0,fetch:0};
 return {calls,options:{now:()=>now,timeoutMs:20,navigator:{permissions:{query:async()=>({state})},
   geolocation:{getCurrentPosition:(success)=>{calls.position++;success({coords,timestamp:now,...overrides});}}},
   fetcher:async()=>{calls.fetch++;return {ok:true,json:async()=>stations};}}};
}
test('uses current app permission and maps Busan without sending or storing coordinates',async()=>{
 const {calls,options:opts}=options();assert.equal(await currentWeatherRegion(opts),'busan');
 assert.equal(calls.position,1);assert.equal(calls.fetch,1);
});
for(const state of ['denied','prompt'])test(`no permission prompt or default city when ${state}`,async()=>{
 const {calls,options:opts}=options(state);assert.equal(await currentWeatherRegion(opts),undefined);
 assert.equal(calls.position,0);assert.equal(calls.fetch,0);
});
test('missing, stale, inaccurate and outside coverage stay unknown',async()=>{
 assert.equal(await currentWeatherRegion({navigator:{}}),undefined);
 for(const override of [{timestamp:now-600001},{timestamp:now+1},{coords:{...coords,accuracy:30000}},
     {coords:{latitude:48.86,longitude:2.35,accuracy:50}}]){
   assert.equal(await currentWeatherRegion(options('granted',override).options),undefined);
 }
 assert.equal(nearestWeatherRegion(stations,{...coords,latitude:NaN}),undefined);
});
test('location stalls do not stall the start indefinitely',async()=>{
 const {options:opts}=options();opts.navigator.permissions.query=()=>new Promise(()=>{});
 assert.equal(await currentWeatherRegion(opts),undefined);
});
test('preview start carries region automatically, choices carry no GPS or weather mutation',async()=>{
 const bodies=[];
 const turn={schema_version:'v3.0',request_id:'location-test',mode:'development_preview',production_enabled:false,
    saved:false,requires_approval:true,status:'awaiting_user',message:'',evidence_refs:[],
    questions:[{id:'q',text:'질문',turn_index:1,choices:[{id:'unknown',label:'모름'}]}]};
 const client=new PreviewClient(async(path,req)=>{bodies.push(JSON.parse(req.body));return {ok:true,json:async()=>turn};},
    ()=>turn.request_id,()=>currentWeatherRegion(options().options));
 const pending=client.start('review');await assert.rejects(client.start('review'),/busy/);await pending;
 assert.equal(bodies[0].weather_region,'busan');
 assert.ok(!JSON.stringify(bodies).match(/latitude|longitude|accuracy/));
 await client.answer('unknown');assert.ok(!('weather_region' in bodies[1]));
});
