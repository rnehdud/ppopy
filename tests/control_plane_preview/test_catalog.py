"""Synthetic catalog contracts; optional actual-catalog QA is run separately, never copied."""
from test_preview import create_app, ControlPlaneV3, TestClient, RecordingGenerator
from tools.control_plane_catalog import Catalog
import json
from hashlib import sha256
import pytest


@pytest.fixture
def catalog(tmp_path):
    path=tmp_path/'skin_engine/config';path.mkdir(parents=True)
    rows={}
    for tag,category,features,status in [
        ('toner','toner',{'product.fragrance':'declared_present'},'usable'),
        ('serum','serum',{},'usable'),('cream','moisturizer',{},'usable'),
        ('sun','sunscreen',{},'usable'),('conflict','serum',{},'conflict')]:
        version=sha256(tag.encode()).hexdigest();pid='TEST-'+tag+'-'+version[:16]
        rows[pid]={'version':version,'name':'테스트 '+tag,'brand':'합성자료','category':category,
                   'features':features,'status':status,'text':'정제수, 향료' if features else None if status=='conflict' else '정제수'}
    raw=json.dumps(rows).encode();(path/'member_sheet_catalog.json').write_bytes(raw)
    cream=next(k for k in rows if k.startswith('TEST-cream'))
    (path/'routine_display_product_types.json').write_text(json.dumps({'catalog_sha256':sha256(raw).hexdigest(),'types':{cream:'cream'}}))
    return Catalog(tmp_path)


def selections(catalog,tags):
    return [dict(product_id=p['id'],version=p['version'],schedule='evening')
            for tag in tags for p in catalog.products.values() if p['name']=='테스트 '+tag]


def run(catalog, tags=('toner','serum','cream'), answers=None, goal='review', setup=None):
    generator=RecordingGenerator();hub=ControlPlaneV3(slm_client=generator)
    if setup:
        original=catalog.start
        def modified(items,goal):
            bridge,doc=original(items,goal);return bridge,setup(bridge,doc)
        catalog.start=modified
    client=TestClient(create_app(hub,catalog=catalog))
    r=client.post('/preview/start',json={'request_id':'catalog-case','goal':goal,'products':selections(catalog,tags)})
    ids=[];answers={'preview.skin_state':'bumps','preview.sufficient:evening':'cream_only',**(answers or {})}
    for _ in range(60):
        assert r.status_code==200,r.text
        body=r.json()
        if body['status']!='awaiting_user':return body,ids,hub._sessions['catalog-case'],generator
        q=body['questions'][0];ids.append(q['id']);opts={c['id'] for c in q['choices']}
        chosen=answers.get(q['id'], 'ordinary' if 'ordinary' in opts else 'unknown')
        assert chosen in opts,(q,chosen)
        r=client.post('/v3/turns',json={'request_id':'catalog-case','choice_selection':{
            'turn_index':q['turn_index'],'question_id':q['id'],'choice_id':chosen}})
    pytest.fail('did not terminate')


def test_catalog_category_search_version_and_unconfirmed_facts(catalog):
    client=TestClient(create_app(ControlPlaneV3(),catalog=catalog))
    for term,category,label in [('cream','cream','크림'),('sun','sunscreen','썬케어'),('serum','serum','에센스/세럼/앰플')]:
        rows=client.get('/preview/catalog',params={'q':term,'category':category}).json()['products']
        assert len(rows)==1 and rows[0]['category_label']==label
    assert client.get('/preview/catalog',params={'q':'no match'}).json()['products']==[]
    conflict=next(p for p in catalog.products.values() if p['name']=='테스트 conflict')
    assert conflict['facts']=={} and conflict['ingredient_disclosure'] is None
    assert client.get('/preview/catalog',params={'category':'invented'}).status_code==422


@pytest.mark.parametrize('bad',['missing','forged_version','duplicate','unknown'])
def test_cannot_start_synthetic_or_forged_products_in_catalog_mode(catalog,bad):
    hub=ControlPlaneV3();client=TestClient(create_app(hub,catalog=catalog))
    payload={'request_id':'bad','goal':'review'}
    if bad!='missing':
        items=selections(catalog,['cream'])
        if bad=='forged_version':items[0]['version']='a'*64
        if bad=='duplicate':items*=2
        if bad=='unknown':items[0]['product_id']='invented'
        payload['products']=items
    assert client.post('/preview/start',json=payload).status_code==422
    assert hub.get_session_snapshot('bad') is None


def test_care_uses_selected_ids_and_versions_and_no_recommendation_plan(catalog):
    body,ids,session,generator=run(catalog)
    assert '테스트 toner + 테스트 serum 단계를 잠시 빼고' in body['message']
    assert '테스트 cream 조합으로 줄여' in body['message']
    assert '이번 트러블의 원인으로 확정한 것은 아니' in body['message']
    assert '잠재적인 자극·알레르기' in body['message']
    assert '향료 노출을 줄이고' in body['message']
    assert '무향료' in body['message']
    assert set(session.bridge.engine.catalog)==set(session.doc['product_versions'])
    assert session.doc['context']['discomfort']=='unknown'
    assert not any('instructions' in key for key,_ in session.doc['afa_review']['history'])
    assert not any('plan' in key for key in generator.requests[0])
    assert {p['name'] for p in generator.requests[0]['product_evidence']}=={'테스트 toner','테스트 serum','테스트 cream'}
    assert all(p['status']=='verified' and p['verification_scope']=='nonclinical_catalog_fields'
               for p in generator.requests[0]['product_evidence'])
    assert 'recommendation_plan' not in json.dumps(body)


@pytest.mark.parametrize('answer',['unknown','skipped','not_tried','uncomfortable'])
def test_insufficient_experience_never_invents_sufficient_cream(catalog,answer):
    body,_,_,_=run(catalog,answers={'preview.sufficient:evening':answer})
    assert '단계를 잠시 빼고' not in body['message']
    assert '충분한 보습 조합이 확인되지 않아' in body['message']


def test_can_retain_serum_and_cream_when_that_reduced_combination_is_confirmed(catalog):
    body,_,_,_=run(catalog,answers={'preview.sufficient:evening':'r2~evening'})
    assert '테스트 toner 단계를 잠시 빼고' in body['message']
    assert '테스트 serum + 테스트 cream 조합으로 줄여' in body['message']


def test_pain_pauses_exact_cosmetic_not_all_functional_products(catalog):
    body,ids,_,_=run(catalog,answers={'r2~evening|context.product_discomfort':'exception'})
    assert '테스트 serum · 저녁: 따갑거나 아픈 부위에는 이 제품 사용을 잠시 쉬어' in body['message']
    assert 'preview.sufficient:evening' not in ids
    assert '미백·주름 개선 등 추가 관리 제품을 새로 늘리지' in body['message']
    assert '특히 레티놀·각질관리처럼 자극을 줄 수 있는 추가 관리' in body['message']
    assert '기능성 제품을 모두 중단' not in body['message']


def test_worsening_blocks_all_local_actions(catalog):
    body,ids,_,_=run(catalog,answers={'safety':'worsening'})
    assert ids==['preview.skin_state','safety']
    assert '### 바꿔볼 점' not in body['message']
    assert '피부과' in body['message']


def test_unknown_or_none_does_not_infer_trouble(catalog):
    for state in ('none','unknown'):
        body,ids,_,_=run(catalog,answers={'preview.skin_state':state})
        assert 'safety' not in ids and 'preview.sufficient:evening' not in ids
        assert '무향료' not in body['message']


def test_existing_instruction_prevents_simplification(catalog):
    body,ids,session,_=run(catalog,setup=lambda b,d:b.edit(d,{'uses.r2~evening.instruction':'individual_plan'}))
    assert 'preview.sufficient:evening' not in ids
    assert '단계를 잠시 빼고' not in body['message']
    assert session.doc['rows'][1]['event_answers']['evening']['instruction']=='individual_plan'


def test_comfort_stays_selected_product_only(catalog):
    body,ids,_,_=run(catalog,goal='comfort',answers={'preview.comfort_focus':'r2~evening'})
    assert all(not key.startswith(('r1~','r3~')) for key in ids)
    assert 'preview.sufficient:evening' not in ids
    assert '무향료' not in body['message']


def test_precaution_does_not_keep_fragranced_cream_as_sole_moisturizer(catalog):
    cream=next(p for p in catalog.products.values() if p['category']=='moisturizer')
    cream['facts']['product.fragrance']={'state':'known','source':'catalog_record','value':'declared_present','reference':cream['version'],'derivation':{'validator_passed':True}}
    body,ids,_,_=run(catalog)
    assert 'preview.sufficient:evening' not in ids
    assert '이 제품만 남기는 조합은 제안하지 않았어요' in body['message']
    assert '단계를 잠시 빼고' not in body['message']
