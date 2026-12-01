"""Capture 24 model inputs from eight synthetic API users; no teacher/model calls.

Uses the same authenticated API/AFA/offline RAG code. Only the record clock is
injected; authentication/session expiry retain the real clock. All time labels
are explicitly synthetic. Capture-only model text is excluded from later history.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
import secrets

import httpx
from fastapi.testclient import TestClient

from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
from tools.slm_user_context_server import create_app
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient

KST=timezone(timedelta(hours=9))


class SyntheticClock:
    def __init__(self,seed=20261202):
        self.rng=random.Random(seed)
        self.now=datetime(2026,3,1,8,tzinfo=KST)
        self.samples=[]
    def __call__(self):
        return self.now.timestamp()
    def advance(self):
        lo=self.now+timedelta(hours=1)
        hi=self.now+timedelta(days=10)
        windows=[]
        day=lo.replace(hour=0,minute=0,second=0,microsecond=0)
        while day<=hi:
            for hour in [8,12,20]:
                start=max(day+timedelta(hours=hour-2),lo)
                end=min(day+timedelta(hours=hour+2),hi)
                if end>=start:windows.append((start,end))
            day+=timedelta(days=1)
        # Merge the shared 10:00 boundary and sample duration, not window count.
        merged=[]
        for start,end in sorted(windows):
            if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
            else:merged.append((start,end))
        total=sum((b-a).total_seconds() for a,b in merged)
        offset=self.rng.random()*total
        for a,b in merged:
            width=(b-a).total_seconds()
            if offset<=width:
                chosen=a+timedelta(seconds=offset)
                break
            offset-=width
        gap=(chosen-self.now).total_seconds()
        assert 3600<=gap<=864000
        self.now=chosen
        self.samples.append(dict(at=self.now.isoformat(),gap_seconds=gap))


def capture(out,seed=20261202):
    out=Path(out)
    if out.exists():raise ValueError('Use a fresh output directory')
    out.mkdir(parents=True)
    rng=random.Random(seed)
    clock=SyntheticClock(seed)
    catalog=Catalog(DEFAULT_CATALOG_ROOT)
    def mock(request):
        return httpx.Response(200,json={'choices':[{'message':{'content':'입력 캡처 전용 모의 응답이에요. 학습 정답이 아니에요.'}}]})
    factory=lambda:ControlPlaneV3(slm_client=OpenAICompatSLMClient('http://capture.invalid','CAPTURE-ONLY',transport=httpx.MockTransport(mock)))
    app=create_app(out/'database',hub_factory=factory,record_clock=clock,
        clock_kind='explicit_synthetic_record_clock',max_events=12,max_history_bytes=6000,include_previous_displays=False)
    captures=[];timeline=[]
    with TestClient(app,base_url='http://127.0.0.1') as api:
        for user in range(8):
            # Each synthetic account has its own timeline; never carry one
            # person's elapsed months into the next person's first visit.
            clock.now=datetime(2026,12,2,8,tzinfo=KST)
            headers={}
            def call(method,path,body=None,*,advance=False):
                if advance:clock.advance()
                response=api.request(method,path,json=body,headers=headers)
                if response.status_code>=400:raise ValueError((response.status_code,response.text))
                return response.json()
            credentials={'username':f'dev-pilot48-{seed}-{user}','password':secrets.token_urlsafe(24)}
            call('POST','/dev/v1/users',credentials)
            token=call('POST','/dev/v1/sessions',credentials)['token']
            headers={'Authorization':'Bearer '+token}
            goal=['review','detail','comfort','combination'][user%4]
            role=['cleanser','moisturizer','sunscreen'][user%3]
            pool=sorted(pid for pid,p in catalog.products.items() if role in p['roles'])
            chosen=rng.sample(pool,2 if goal=='combination' or user>=4 else 1)
            selections=[dict(product_id=pid,version=catalog.products[pid]['version'],schedule='morning' if role=='sunscreen' else rng.choice(['morning','evening','both'])) for pid in chosen]
            def finish(row):
                for step in range(30):
                    if row['response']['status']!='awaiting_user':return row
                    question=row['response']['questions'][0]
                    options=[c['id'] for c in question['choices'] if c['id']!='stop']
                    field=question['id'].split('|')[-1]
                    if field in {'safety','context.product_discomfort'}:
                        value='ordinary' if 'ordinary' in options else rng.choice(options)
                    elif field=='preview.skin_state':value=rng.choice([c for c in options if c in {'none','dry','unknown'}] or options)
                    else:value=rng.choice(options)
                    payload=dict(request_key=f"pilot-{row['id']}-{row['revision']}-{step}",expected_revision=row['revision'],
                        choice_selection=dict(turn_index=question['turn_index'],question_id=question['id'],choice_id=value))
                    row=call('POST',f"/dev/v1/reviews/{row['id']}/turns",payload,advance=True)
                raise ValueError('Question budget reached; no forced approval/answer')
            def collect(row,stage):
                raw=call('GET',f"/dev/v1/reviews/{row['id']}/context")
                calls=[c for t in raw['turns'] for c in t['slm_calls']]
                if not calls:raise ValueError('No SLM call for selected checkpoint')
                c=calls[-1]
                captures.append(dict(id=f'ctx-sim-{len(captures)+1:04d}',user_index=user,stage=stage,goal=goal,
                    catalog_role=role,core_request=c['request'],model_input=c['user_context_projection']['model_input'],
                    model_messages=c['user_context_projection']['messages'],api_review_id=row['id'],
                    api_revision=row['revision'],api_response=row['response'],mock_response_not_teacher=c['response_before_guardrail']))
                timeline.append(dict(user_index=user,stage=stage,at=clock.now.isoformat(),review_id=row['id']))
            row=finish(call('POST','/dev/v1/reviews',dict(request_key=f'user-{user}-first',data_kind='synthetic_only',products=selections,goal=goal),advance=True))
            collect(row,'first_visit')
            raw=call('GET',f"/dev/v1/reviews/{row['id']}/context")
            controls=[c for c in raw['controls'] if c['path'].endswith('|context.product_discomfort')]
            if not controls:controls=[c for c in raw['controls'] if c['path']!='afa.stop' and c.get('labels')]
            if not controls:raise ValueError('No exposed answer replacement')
            control=controls[0]
            previous=next((t['input']['choice_selection']['choice_id'] for t in reversed(raw['turns']) if t['input'].get('choice_selection') and t['input']['choice_selection']['question_id']==control['path']),None)
            options=[v for v in control['labels'] if v!=previous]
            value='exception' if user%2 and 'exception' in options else rng.choice(options)
            row=finish(call('POST',f"/dev/v1/reviews/{row['id']}/turns",dict(request_key=f'user-{user}-replace',expected_revision=row['revision'],
                choice_selection=dict(turn_index=row['response']['trace']['turn_index'],question_id=control['path'],choice_id=value)),advance=True))
            collect(row,'answer_replaced')
            row=finish(call('POST','/dev/v1/reviews',dict(request_key=f'user-{user}-return',data_kind='synthetic_only',products=selections,goal=goal),advance=True))
            collect(row,'return_visit')
            call('DELETE','/dev/v1/sessions/current')
    assert len(captures)==24
    (out/'captures.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in captures),encoding='utf-8',newline='\n')
    summary=dict(seed=seed,rows=24,users=8,timeline=timeline,clock_samples=clock.samples,
        catalog_products=len(catalog.products),catalog_version=catalog.version,
        record_clock='explicit_synthetic_not_wall_time',auth_clock='real_wall_time',
        model_calls_real=0,teacher_outputs_present=False,AFA_and_RAG_code_modified=False,
        retrieval_backend='team_default_offline_not_Qwen_embedding_measurement')
    (out/'capture_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    print(json.dumps(dict(rows=len(captures),api_inputs=len(clock.samples),modes=[r['model_input']['mode'] for r in captures]),ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--seed',type=int,default=20261202)
    args=p.parse_args();capture(args.out,args.seed)
