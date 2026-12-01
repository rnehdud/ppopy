"""Seeded synthetic button/product choices through the team's authenticated API.

--dry-run uses real API/AFA/offline RAG/SQLite but an HTTP model test double.
Without --dry-run, the existing server/host must already be running. This tool
never deploys a model, changes AFA, or cancels another process.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import random
import secrets

from tools.slm_dev import Client, private_json
from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT


def simulate(client, catalog, out, *, users=4, max_turns=16, seed=20261202, model_double=False):
    out=Path(out)
    if out.exists():
        raise ValueError('Use a new output directory; raw evidence is never overwritten')
    out.mkdir(parents=True)
    rng=random.Random(seed)
    totals=Counter()
    products=sorted(catalog.products)
    for index in range(users):
        username=f'dev-ctx-{seed}-{index:03d}'
        password=secrets.token_urlsafe(24)  # Ephemeral; not logged, exported or committed.
        client.call('POST','/dev/v1/users',{'username':username,'password':password},authenticated=False)
        session=client.call('POST','/dev/v1/sessions',{'username':username,'password':password},authenticated=False)
        client.session=session
        health=client.call('GET','/dev/v1/catalog')
        if health['catalog_version']!=catalog.version:
            raise ValueError('Simulator and API catalog versions differ')
        chosen=rng.sample(products,rng.randint(1,2))
        selections=[dict(product_id=pid,version=catalog.products[pid]['version'],
                         schedule=rng.choice(['morning','evening','both'])) for pid in chosen]
        totals.update('product_category:'+catalog.products[pid]['display_category'] for pid in chosen)
        start_input=dict(request_key=f'ctx-{seed}-{index}-start',data_kind='synthetic_only',products=selections,goal='review')
        row=client.call('POST','/dev/v1/reviews',start_input)
        transactions=[dict(operation='start',input=start_input,output=row)]
        correction_done=False
        for step in range(max_turns):
            question=next(iter(row['response']['questions']),None)
            if question:
                options=[c['id'] for c in question['choices'] if c['id']!='stop']
                qid=question['id']
                choice=rng.choice(options)
            elif not correction_done:
                context=client.call('GET',f"/dev/v1/reviews/{row['id']}/context")
                answered={t['input']['choice_selection']['question_id']:t['input']['choice_selection']['choice_id']
                          for t in context['turns'] if t['input'].get('choice_selection')}
                controls=[c for c in context['controls'] if c['path'] in answered
                          and any(value!=answered[c['path']] for value in c.get('labels',{}))]
                if not controls:
                    break
                control=rng.choice(controls)
                qid=control['path']
                choice=rng.choice([value for value in control['labels'] if value!=answered[qid]])
                correction_done=True
                totals['answer_replacements']+=1
            else:
                break
            payload=dict(request_key=f'ctx-{seed}-{index}-{step}',expected_revision=row['revision'],
                         choice_selection=dict(turn_index=row['response']['trace']['turn_index'],question_id=qid,choice_id=choice))
            route=f"/dev/v1/reviews/{row['id']}/turns"
            row=client.call('POST',route,payload)
            # Repeat the same write once to verify existing idempotence.
            if step==0:
                assert client.call('POST',route,payload)==row
                totals['idempotent_replays']+=1
            transactions.append(dict(operation='answer',input=payload,output=row))
        if row['response']['status']=='awaiting_user':
            payload=dict(request_key=f'ctx-{seed}-{index}-budget-stop',expected_revision=row['revision'],
                         choice_selection=dict(turn_index=row['response']['trace']['turn_index'],question_id='afa.stop',choice_id='stop'))
            row=client.call('POST',f"/dev/v1/reviews/{row['id']}/turns",payload)
            transactions.append(dict(operation='explicit_stop_at_simulation_budget',input=payload,output=row))
            totals['explicit_budget_stops']+=1
        raw=client.call('GET',f"/dev/v1/reviews/{row['id']}/context")
        for turn in raw['turns']:
            for call in turn['slm_calls']:
                projection=call.get('user_context_projection')
                if projection:
                    wire=projection['model_input']
                    for field in ['mode','confirmed_observations','product_evidence','rag_chunks','allowed_evidence_refs','distractor_refs']:
                        assert wire[field]==call['request'][field]
                    assert not {'kb_judgments','kb_card_context','weather_context'} & set(wire)
                    totals['model_input_core_unchanged']+=1
                totals['slm_calls']+=1
        totals['users']+=1
        totals['turns']+=len(raw['turns'])
        totals['status:'+row['response']['status']]+=1
        private_json(out/f'user-{index:03d}.json',dict(data_kind='synthetic_only',
            model_test_double=model_double,transactions=transactions,context=raw),overwrite=False)
        client.call('DELETE','/dev/v1/sessions/current')
        client.session={}
    summary=dict(seed=seed,catalog_version=catalog.version,catalog_population=len(products),
        product_sampling='uniform over the entire bundled catalog; one or two distinct products per synthetic account',
        button_sampling='uniform over currently exposed non-stop choices; one answer replacement when available',
        counters=dict(totals),model_test_double=model_double,
        inference_quality_measured=False,representative_population_estimate=False,
        production_enabled=False,human_review='unreviewed')
    private_json(out/'summary.json',summary,overwrite=False)
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='http://127.0.0.1:4193')
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--users',type=int,default=4)
    parser.add_argument('--max-turns',type=int,default=16)
    parser.add_argument('--seed',type=int,default=20261202)
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    if not 1<=args.users<=1000 or not 1<=args.max_turns<=100:
        parser.error('users must be 1..1000, max-turns 1..100')
    catalog=Catalog(DEFAULT_CATALOG_ROOT)
    if args.dry_run:
        import httpx
        from fastapi.testclient import TestClient
        from tools.slm_user_context_server import create_app
        from beauty_agent.control_plane import ControlPlaneV3
        from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
        def response(request):
            return httpx.Response(200,json={'choices':[{'message':{'content':'모의 HTTP 응답이에요. 실제 모델 추론이 아니에요.'}}]})
        factory=lambda:ControlPlaneV3(slm_client=OpenAICompatSLMClient('http://mock-model.invalid','MOCK-NOT-QWEN',transport=httpx.MockTransport(response)))
        class InProcessClient:
            session={}
            def call(self,method,route,body=None,*,authenticated=True):
                headers={'Authorization':'Bearer '+self.session['token']} if authenticated else {}
                result=api.request(method,route,json=body,headers=headers)
                result.raise_for_status()
                return result.json()
        with TestClient(create_app(args.out.parent/(args.out.name+'-database'),hub_factory=factory),base_url='http://127.0.0.1') as api:
            summary=simulate(InProcessClient(),catalog,args.out,users=args.users,max_turns=args.max_turns,seed=args.seed,model_double=True)
    else:
        client=Client(args.url,args.out.parent/(args.out.name+'-unused-session.json'))
        summary=simulate(client,catalog,args.out,users=args.users,max_turns=args.max_turns,seed=args.seed)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
