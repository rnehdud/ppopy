"""User-authorized default, with product identity and use-context boundaries."""
import json
from pathlib import Path
import pytest
from skin_engine.kb_preview.routine import RoutineEngine
from skin_engine.kb_preview.onboarding import Onboarding

@pytest.fixture
def engine():
    data=json.loads(Path('skin_engine/kb_preview/routine_catalog.json').read_text())
    return RoutineEngine(catalog={p['id']:p for p in data['products']})

def check(engine, second='SYN-A', first='SYN-C', **changes):
    uses=[dict(id='a',product_id=first,site='face',session='evening',mode='sequential',instruction='none',discomfort='none'),
          dict(id='b',product_id=second,site='face',session='evening',mode='sequential',instruction='none',discomfort='none')]
    uses[1].update(changes)
    return [r for r in engine.evaluate(dict(project='Poppy',mode='development_preview',uses=uses))['results'] if r['action']=='pair']

@pytest.mark.parametrize('role',['aha_exfoliating','bha_exfoliating','copper_peptide_care'])
def test_same_session_and_reversed_order(engine,role):
    engine.catalog['TEST']={**engine.catalog['SYN-A'],'id':'TEST','roles':[role]}
    for a,b in [('SYN-C','TEST'),('TEST','SYN-C')]:
        rows=check(engine,b,a)
        assert rows[0]['card_id']=='B-G18' and rows[0]['comparison_status']=='difference'
        assert '아침·저녁' in rows[0]['text']
        expected='COSRX-BLUE-C' if role=='copper_peptide_care' else 'COSRX-C23-ACIDS'
        assert expected in [s['id'] for s in rows[0]['sources']]

@pytest.mark.parametrize('changes,status',[
    ({'session':'morning'},'not_applicable'),({'site':'body'},'not_applicable'),
    ({'session':'unknown'},'unknown'),({'instruction':'individual_plan'},'exception')])
def test_scope(engine,changes,status):
    row=check(engine,**changes)[0]
    assert row['comparison_status']==status
    if changes.get('session')=='morning':assert '보장은 아니' in row['text']

def test_derivative_general_acid_and_same_product_excluded(engine):
    assert not check(engine,first='SYN-D')
    engine.catalog['TEST']={**engine.catalog['SYN-A'],'id':'TEST','roles':['moisturizer'],'ingredients':['Citric Acid']}
    assert not check(engine,'TEST')
    engine.catalog['BOTH']={**engine.catalog['SYN-A'],'id':'BOTH','roles':['ascorbic_acid_care','aha_exfoliating']}
    assert check(engine,'BOTH','BOTH')[0]['comparison_status']=='not_applicable'

def test_unverified_product_version_not_promoted(engine):
    engine.catalog['TEST']={**engine.catalog['SYN-C'],'id':'TEST','kind':'actual_public_label'}
    assert not check(engine,first='TEST')

def test_onboarding_exposes_new_pair(engine):
    f=Onboarding(engine);d=f.draft([{'product_id':k} for k in ['SYN-C','SYN-A']])
    d=f.edit(d,{f'rows.r{i}.{k}':v for i in (1,2) for k,v in {'schedule':'evening','frequency':'regular'}.items()})
    d=f.confirm(d);r=f.evaluate(d)
    assert any(x['card_id']=='B-G18' and x['comparison_status']=='difference' for x in r['engine_result']['results'])
    assert any('mode' in x['path'] for x in r['questions'])
