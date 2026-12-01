"""Capture 48 independent SLM requests from coherent synthetic API users.

Only choices exposed by the real development API are sent. Stable preferences
are reused across three visits; a small planned habit change is not a clinical
improvement. No inference/training/paid services. Private DB/auth stay in outputs.
"""
import argparse
from datetime import datetime,timedelta
import hashlib
import json
from pathlib import Path
import random
import re
import secrets

import httpx
from fastapi.testclient import TestClient
from tools.control_plane_catalog import Catalog,DEFAULT_CATALOG_ROOT
from tools.slm_context_pilot_simulator import SyntheticClock,KST
from tools.slm_user_context_server import create_app
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient


def facial_catalog_pool(catalog,role):
    # Simulation scenario eligibility only, not verification of product claims.
    excluded=re.compile(r'래쉬|브로우|속눈썹|아이크림|아이세럼|아이 세럼|아이리무버|립|바디|핸드|헤어|풋|키즈|베이비',re.IGNORECASE)
    return sorted(pid for pid,p in catalog.products.items() if role in p['roles'] and not excluded.search(p['name']))


class HumanChoices:
    """A person's stable answer cache, not independent dice on every question."""
    def __init__(self,rng,kind):
        self.rng,self.kind,self.cache=rng,kind,{}
        # The real UI has no "dry" skin-state choice. Do not invent that enum
        # or accidentally choose "none"; report dryness in its real question.
        self.skin={'stable':'none','dry':'unknown','friction':'none','uncertain':'unknown','localized_discomfort':'irritated'}[kind]

    def choose(self,question_id,options,visit):
        field=question_id.split('|')[-1]
        preferred={
            'preview.skin_state':[self.skin],
            'context.product_discomfort':['exception' if self.kind=='localized_discomfort' and question_id.startswith('r1~') else 'ordinary'],
            'safety':['ordinary'],
            'method.friction':['strong' if self.kind=='friction' and visit==0 else 'gentle','weak'],
            'method.drying':['rubbing_strongly' if self.kind=='friction' and visit==0 else 'pat_gently'],
            'skin.dryness':['persistent' if self.kind=='dry' else 'none','unknown'],
            'moisturizing.after_wash_delay':['until_completely_dry' if self.kind=='dry' and visit==0 else 'prompt_while_slightly_damp'],
            'moisturizing.comfort':['persistent_stinging' if self.kind=='localized_discomfort' and question_id.startswith('r1~') else 'comfortable'],
            'sun.coverage_gaps':['none'],
            'sun.outdoor_time':['prolonged','short'],
            'sun.water_contact':['no','none','ordinary'],
            'sun.sweat':['no','none','ordinary'],
            'preview.pair_mode':['sequential'],
            'application.flow':['none','ordinary','not_running'],
        }
        uncertain= self.kind=='uncertain' and field not in {'safety','context.product_discomfort','preview.pair_mode'}
        if uncertain and 'unknown' in options:return 'unknown'
        for value in preferred.get(field,[]):
            if value in options:return value
        if question_id in self.cache and self.cache[question_id] in options:return self.cache[question_id]
        excluded={'unknown','skipped','skip','declined','conflicting','not_applicable','stop'}
        ordinary=[value for value in options if value not in excluded]
        # Identity/amount/pH cannot be learned just because a button exists.
        if field.startswith(('product.','dose.')) and 'unknown' in options:value='unknown'
        elif field in {'preview.comfort_focus','preview.pair_focus'}:value=self.rng.choice(ordinary or options)
        else:value='unknown' if 'unknown' in options else self.rng.choice(ordinary or options)
        self.cache[question_id]=value
        return value


def capture(out,seed=2026120202):
    out=Path(out)
    if out.exists():raise ValueError('Fresh output directory required')
    out.mkdir(parents=True)
    rng=random.Random(seed);clock=SyntheticClock(seed);catalog=Catalog(DEFAULT_CATALOG_ROOT)
    def response(request):return httpx.Response(200,json={'choices':[{'message':{'content':'입력 캡처 전용 모의 응답이에요. 학습 정답이 아니에요.'}}]})
    factory=lambda:ControlPlaneV3(slm_client=OpenAICompatSLMClient('http://capture.invalid','CAPTURE-ONLY',transport=httpx.MockTransport(response)))
    app=create_app(out/'database',hub_factory=factory,record_clock=clock,clock_kind='explicit_synthetic_record_clock',
        max_events=8,max_history_bytes=4500,include_previous_displays=False)
    captures=[];profiles=[];actions=[];gaps=[]
    kinds=['stable']*5+['dry']*4+['uncertain']*3+['friction']*2+['localized_discomfort']*2
    rng.shuffle(kinds)
    with TestClient(app,base_url='http://127.0.0.1') as api:
        for user in range(16):
            clock.now=datetime(2026,12,2,8,tzinfo=KST)
            headers={}
            def call(method,path,body=None,*,within_visit=False):
                if within_visit:
                    seconds=rng.randint(20,120);clock.now+=timedelta(seconds=seconds)
                    gaps.append(dict(user=user,kind='within_visit',seconds=seconds))
                r=api.request(method,path,json=body,headers=headers)
                if r.status_code>=400:raise ValueError((r.status_code,r.text))
                if method=='POST' and '/reviews/' in path:
                    actions.append(dict(user_index=user,recorded_at=clock.now.isoformat(),review_id=path.split('/')[4],
                        request=body,response_status=r.json()['response']['status']))
                return r.json()
            credentials=dict(username=f'dev-human-{seed}-{user}',password=secrets.token_urlsafe(24))
            call('POST','/dev/v1/users',credentials)
            headers={'Authorization':'Bearer '+call('POST','/dev/v1/sessions',credentials)['token']}
            goal=['review','detail','comfort','combination'][user%4]
            kind=kinds[user]
            role='moisturizer' if kind=='dry' else 'cleanser' if kind=='friction' else rng.choice(['cleanser','moisturizer','sunscreen'])
            roles=[role]
            if goal=='combination':roles=['moisturizer','sunscreen']
            elif user%5==0:roles.append('moisturizer' if role!='moisturizer' else 'sunscreen')
            selected=[]
            for selected_role in roles:
                pool=facial_catalog_pool(catalog,selected_role)
                pid=rng.choice(pool)
                selected.append(dict(product_id=pid,version=catalog.products[pid]['version'],
                    schedule='morning' if selected_role=='sunscreen' or goal=='combination' else rng.choice(['morning','evening'])))
            person=HumanChoices(rng,kind)
            profiles.append(dict(user_index=user,profile=kind,goal=goal,products=selected,
                source='simulation_driver_only_not_extra_model_facts',planned_change='one_habit_between_visits_not_clinical_outcome'))
            for visit in range(3):
                if visit:
                    clock.advance();gaps.append(dict(user=user,kind='between_visits',seconds=clock.samples[-1]['gap_seconds']))
                def finish(row):
                    for step in range(40):
                        if row['response']['status']!='awaiting_user':return row
                        q=row['response']['questions'][0]
                        value=person.choose(q['id'],[x['id'] for x in q['choices'] if x['id']!='stop'],visit)
                        payload=dict(request_key=f"human-{row['id']}-{row['revision']}",expected_revision=row['revision'],
                            choice_selection=dict(turn_index=q['turn_index'],question_id=q['id'],choice_id=value))
                        row=call('POST',f"/dev/v1/reviews/{row['id']}/turns",payload,within_visit=True)
                    raise ValueError('Question budget reached; no forced completion')
                row=finish(call('POST','/dev/v1/reviews',dict(request_key=f'user-{user}-visit-{visit}',
                    data_kind='synthetic_only',products=selected,goal=goal)))
                raw=call('GET',f"/dev/v1/reviews/{row['id']}/context")
                # Only four users reselect a non-safety answer in the first visit.
                if visit==0 and user%4==0:
                    controls=[c for c in raw['controls'] if c['path'].split('|')[-1] in {'method.friction','method.drying'}]
                    if controls:
                        ctrl=controls[0];previous=next(t['input']['choice_selection']['choice_id'] for t in reversed(raw['turns'])
                            if t['input'].get('choice_selection') and t['input']['choice_selection']['question_id']==ctrl['path'])
                        alternatives=[x for x in ctrl['labels'] if x!=previous and x not in {'stop','skipped','declined','conflicting','not_applicable'}]
                        if alternatives:
                            value='gentle' if 'gentle' in alternatives else 'pat_gently' if 'pat_gently' in alternatives else 'unknown' if 'unknown' in alternatives else alternatives[0]
                            person.cache[ctrl['path']]=value
                            row=finish(call('POST',f"/dev/v1/reviews/{row['id']}/turns",dict(request_key=f'user-{user}-reselect',expected_revision=row['revision'],
                                choice_selection=dict(turn_index=row['response']['trace']['turn_index'],question_id=ctrl['path'],choice_id=value)),within_visit=True))
                            raw=call('GET',f"/dev/v1/reviews/{row['id']}/context")
                calls=raw['turns'][-1]['slm_calls']
                assert calls,'Do not reuse stale calls from a previous turn'
                current=calls[-1]
                projection=current['user_context_projection']
                captures.append(dict(id=f'ctx-human-{len(captures)+1:04d}',user_index=user,visit_index=visit,
                    goal=goal,catalog_roles=roles,core_request=current['request'],model_input=projection['model_input'],
                    model_messages=projection['messages'],api_review_id=row['id'],api_revision=row['revision'],
                    api_status=row['response']['status'],recorded_at=clock.now.isoformat()))
            call('DELETE','/dev/v1/sessions/current')
    assert len(captures)==48
    def writel(name,rows):(out/name).write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8',newline='\n')
    writel('captures.jsonl',captures);writel('actions.jsonl',actions)
    summary=dict(seed=seed,rows=48,users=16,visits_per_user=3,profiles=profiles,time_gaps=gaps,
        product_policy='stable_exact_catalog_ID_version_across_three_visits',
        scenario_eligibility='name_screen_excludes_eye_lip_body_hair_hand_child_specialized_products_for_this_general_facial_scenario_only_not_catalog_correction',
        choice_policy='persistent_profile_and_cached_choices_with_limited_habit_change',
        profile_sampling='designed_coverage_5_stable_4_dry_3_uncertain_2_friction_2_localized_then_seed_shuffle_not_population_sample',
        questionnaire_timing='20_to_120_seconds_between_answers',revisit_timing='1_hour_to_10_days_in_KST_day_windows',
        record_clock='explicit_synthetic_not_wall_clock',occurred_at='unknown',auth_clock='real_wall_clock',
        model_calls_real=0,teacher_outputs_present=False,retrieval_backend='team_default_offline_not_Qwen_embedding_measurement',
        catalog_products=len(catalog.products),catalog_version=catalog.version,
        capture_producer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    from collections import Counter
    print(json.dumps(dict(rows=48,api_answer_writes=len(actions),modes=dict(Counter(r['model_input']['mode'] for r in captures))),ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--seed',type=int,default=2026120202)
    args=p.parse_args();capture(args.out,args.seed)
