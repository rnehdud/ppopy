"""Real member gate + original catalog search; fake SDK and disposable PG."""
from copy import deepcopy
import json
import pytest
from test_app_public_auth_composition import composed,worker,public_vault,public_member,apple_tokens,google_tokens
from test_app_public_member_composition import request
from skin_engine.config_loader import load
from skin_engine.consumer_api import search_catalog_products


@pytest.fixture(autouse=True)
def synthetic_canonical_package(monkeypatch):
    """Compose an isolated catalog from this test's verified synthetic source.

    Production source mismatches still fail closed; tests do not replace the
    workspace catalog or grant fixture products production authority.
    """
    from skin_engine import member_catalog
    from skin_engine.member_sheet_catalog import RESOURCE,HISTORY
    from tools.build_canonical_catalog import compile_catalog
    active=json.loads(RESOURCE.read_bytes());history=json.loads(HISTORY.read_bytes())
    def compiled(source):
        return member_catalog.MemberCatalog(compile_catalog(source,source,active,history,include_display_sources=False))
    monkeypatch.setattr(member_catalog,'from_source',compiled)


def search(h,query,*,status=200,body=None,token=None):
    return h.raw_call('POST','/api/v1/app/products/search',body if body is not None else dict(version=load('app_public_catalog_search_review')['version'],query=query),status=status,token=token)


def test_original_catalog_results_require_active_member_and_do_not_reserve_store_query_or_read_material(composed,tmp_path):
    h=composed;h.login_provider('google');old=len(h.secret_calls);engines=len(h.engine_calls);calls=len(h.rds.calls)
    catalog=h.engine_review[0];query=catalog['products'][0]['product']['name']
    before=h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']
    result=search(h,query)
    assert result==search_catalog_products(query,catalog) and result['auto_confirmed'] is False
    assert all(c['requires_user_confirmation'] is True for c in result['candidates'])
    assert len(h.secret_calls)==old and len(h.engine_calls)==engines
    assert h.db.execute('SELECT count(*) AS n FROM care_sensitive.app_history_record').fetchone()['n']==before
    tail=h.rds.calls[calls:];assert all(c[0]!='commit' for c in tail)
    assert all(not str(c[1].get('sql','')).lstrip().upper().startswith(('INSERT','UPDATE','DELETE')) for c in tail if len(c)>1 and isinstance(c[1],dict))
    assert all(query not in str(c) for c in tail)
    (tmp_path/'synthetic-public-catalog-wire.json').write_text(json.dumps(dict(kind='SYNTHETIC_PUBLIC_CATALOG_WIRE_NOT_LIVE',query=query,response=result),sort_keys=True,indent=2)+'\n')


def test_opt_in_ingredient_response_retains_member_gate_and_legacy_contract(composed):
    h=composed;h.login_provider('google');catalog=h.engine_review[0];query=catalog['products'][0]['product']['name']
    version=load('app_public_catalog_search_review')['version']
    legacy=search(h,query)
    expanded=search(h,query,body=dict(version=version,query=query,include_ingredients=True))
    assert legacy==search_catalog_products(query,catalog)
    assert all('ingredient_disclosure' not in c for c in legacy['candidates'])
    assert all('ingredient_disclosure' in c for c in expanded['candidates'])
    assert [{k:v for k,v in c.items() if k!='ingredient_disclosure'} for c in expanded['candidates']]==legacy['candidates']


def test_sheet_search_cannot_promote_intake_observations_to_verified_disclosure(composed):
    from skin_engine.member_sheet_catalog import catalog
    h=composed;h.login_provider('google')
    products, active=catalog();active_ids={row[0] for row in active}
    for status in ('usable','unconfirmed','conflict','missing','shared_label'):
        pid=next(pid for pid,p in products.items() if pid in active_ids and p['formula_status']==status)
        query=products[pid]['name']
        response=search(h,query,body=dict(version=load('app_public_catalog_search_review')['version'],
            query=query,include_ingredients=True))
        row=next(row for row in response['candidates'] if row['product_id']==pid)
        assert row['recommendation_eligible'] is False
        assert row['ingredient_disclosure'] is None


def test_opted_in_member_receives_only_source_bound_ingredient_transcription(composed):
    import hashlib
    from skin_engine.catalog_build import normalize
    from skin_engine.app_public_auth_composition import compose_public_auth_routes
    from skin_engine.app_public_dispatch import PublicAuthDispatcher
    from tools.consumer_engine_review import capture_review,review_digest
    h=composed;h.login_provider('google');catalog=deepcopy(h.engine_review[0]);entry=catalog['products'][0]
    tokens=['정제수','1,2-헥산다이올'];names=[normalize(token) for token in tokens]
    entry['product'].update(verified_by_owner=True,source_url='https://brand.example/product',
        normalized_ingredient_hash=hashlib.sha256('\x1f'.join(names).encode()).hexdigest(),ingredient_version_observed_at='2026-10-20')
    entry['ingredients_raw']=[dict(position=i,token_raw=token,name_normalized=name) for i,(token,name) in enumerate(zip(tokens,names),1)]
    manifest=capture_review(catalog);context=h.app._context
    routes=compose_public_auth_routes(context=context,client_factory=h.fixture_client,after_commit_wakeup=lambda operation:operation.check(),
        catalog=catalog,manifest=manifest,expected_manifest_digest=review_digest(manifest))
    h.app=PublicAuthDispatcher(context=context,routes=routes)
    query=entry['product']['name'];version=load('app_public_catalog_search_review')['version']
    legacy=search(h,query);expanded=search(h,query,body=dict(version=version,query=query,include_ingredients=True))
    product_id=entry['product']['product_id']
    before=next(c for c in legacy['candidates'] if c['product_id']==product_id)
    after=next(c for c in expanded['candidates'] if c['product_id']==product_id)
    assert 'ingredient_disclosure' not in before
    assert after['ingredient_disclosure']=={'text':'정제수, 1,2-헥산다이올','observed_at':'2026-10-20'}


@pytest.mark.parametrize('query',['person@example.com','010-1234-5678','제품\n이름','x'*201,'',None])
def test_invalid_search_stops_before_any_SDK_or_provider(composed,query):
    h=composed;h.login_provider('apple');calls=len(h.rds.calls);clients=len(h.clients);secret=len(h.secret_calls)
    assert search(h,query,status=422)['code']=='invalid_product_query'
    assert len(h.rds.calls)==calls and len(h.clients)==clients and len(h.secret_calls)==secret


def test_unknown_or_closed_member_cannot_search(composed):
    h=composed;h.login_provider('kakao');query=h.engine_review[0]['products'][0]['product']['name']
    assert search(h,query,token='x'*43,status=401)['code']=='member_search_session_required'
    h.raw_call('DELETE','/api/v1/app/account/withdrawal',status=202)
    assert search(h,query,status=401)['code']=='member_search_session_required'


def test_member_read_remains_available_when_new_input_is_paused(composed):
    h=composed;h.login_provider('google');h.environment['APP_MEMBER_INTAKE_PAUSED']='true'
    query=h.engine_review[0]['products'][0]['product']['name'];assert search(h,query)['candidates']


def test_changed_session_during_search_withholds_candidate_reply(composed,monkeypatch):
    from skin_engine.member_catalog import MemberCatalog
    h=composed;h.login_provider('apple');original=MemberCatalog.search
    def changed(catalog,query,**kwargs):
        result=original(catalog,query,**kwargs)
        h.db.execute("DELETE FROM service.participant_session WHERE encode(token_digest,'hex')=%s",(__import__('hashlib').sha256(h.token.encode()).hexdigest(),))
        return result
    monkeypatch.setattr(MemberCatalog,'search',changed)
    assert search(h,h.engine_review[0]['products'][0]['product']['name'],status=401)['code']=='member_search_session_changed'


def test_duplicate_or_extra_query_body_is_not_accepted(composed):
    h=composed;h.login_provider('google');event=request('POST','/api/v1/app/products/search',token=h.token)
    version=load('app_public_catalog_search_review')['version'];event['body']='{"version":'+json.dumps(version)+',"query":"x","qu\\u0065ry":"y"}'
    before=len(h.clients);assert h.app.dispatch(event)['statusCode']==422 and len(h.clients)==before
    assert search(h,'valid',body=dict(version=version,query='valid',account_ref='forged'),status=422)['code']=='invalid_product_query'


def test_member_can_find_each_sheet_formula_state_without_disclosing_another_version(composed):
    from skin_engine.member_sheet_catalog import catalog

    h = composed
    h.login_provider('google')
    products, _ = catalog()
    for state in ('usable', 'unconfirmed', 'conflict', 'missing'):
        product = next(row for row in products.values() if row['formula_status'] == state)
        found = search(h, product['name'])
        candidate = next(row for row in found['candidates'] if row['product_id'] == product['id'])
        assert candidate['product_id'].endswith('-' + product['version'][:16])
        assert candidate['recommendation_eligible'] is False
        assert found['auto_confirmed'] is False
