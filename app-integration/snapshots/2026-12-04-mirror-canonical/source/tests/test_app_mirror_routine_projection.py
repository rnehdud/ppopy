from copy import deepcopy
from datetime import datetime, timezone
import json
import pytest

from skin_engine import app_mirror_routine_projection as m

def product(key,name,category='serum'):
    return dict(id=key,brand='브랜드',name=name,option='',evidence_status='review_required',match_source='manual',
                frequency='unknown',depletion_status='not_tracking',source_url=None,provenance_hash=None,category=category)

def envelope():
    return dict(revision=4,portfolio=dict(version='1.3.0',products=[product('p1','첫 제품','cleanser'),product('p2','두번째 제품'),product('p3','세번째 제품')],
                periods={'am':['p1','p2'],'pm':['p3','p1','p2']},morning_water_only=False,
                weekly_plans={'p1':{'mode':'daily','am':list(range(1,8)),'pm':list(range(1,8))},
                              'p2':{'mode':'weekdays','am':[5],'pm':[5]},'p3':{'mode':'weekdays','am':[],'pm':[4]}}))

def test_exact_registered_order_with_today_schedule_and_no_ids():
    rows=m.routine_rows(envelope(),'2026-12-04')
    assert rows[1]['slot']=='routine_evening'
    assert rows[1]['summary']=='1. 브랜드 첫 제품\n2. 브랜드 두번째 제품'
    assert rows[0]['time_label']=='2026-12-04'
    assert all(set(r)=={'slot','title','time_label','summary'} for r in rows)
    assert all(len(r['summary'])<=2000 for r in rows)
    wire=json.dumps(rows,ensure_ascii=False)
    for private in ('p1','p2','p3','revision','provenance_hash','source_url'):assert private not in wire

def test_water_only_and_unset_are_not_fabricated_as_daily():
    e=envelope();e['portfolio']['morning_water_only']=True;e['portfolio']['weekly_plans'].pop('p2')
    r=m.routine_rows(e,'2026-12-04')[0]
    assert r['summary']=='1. 물 세안\n사용 요일 미설정 1개 · 앱에서 확인해 주세요.'
    e['portfolio']['products'][1]['category']=None
    e['portfolio']['weekly_plans']['p2']={'mode':'daily','am':list(range(1,8)),'pm':[]}
    assert m.routine_rows(e,'2026-12-04')[0]['summary']=='물 세안과 제품 구분을 앱에서 확인해 주세요.'

def test_nonmatching_day_and_needed_only_excluded():
    e=envelope();e['portfolio']['weekly_plans']['p1']={'mode':'as_needed','am':[],'pm':[]}
    assert m.routine_rows(e,'2026-12-06')[1]['summary']=='오늘 이 시간대에 사용하도록 저장한 제품이 없어요.'

def test_names_are_not_cut_or_replaced_with_generic_instructions():
    e=envelope();e['portfolio']['products'][0]['name']='긴 제품명\n원문'
    assert '1. 브랜드 긴 제품명 원문' in m.routine_rows(e,'2026-12-04')[1]['summary']
    e['portfolio']['periods']['pm']=['missing']
    with pytest.raises(ValueError):m.routine_rows(e,'2026-12-04')

def test_held_empty_and_original_guidance_unchanged(monkeypatch):
    from skin_engine.kb_preview import member_completion
    calls=[]
    monkeypatch.setattr(member_completion,'_portfolio_snapshot',lambda ctx:(calls.append(ctx) or envelope(),[]))
    class Context:now=datetime(2026,12,3,16,tzinfo=timezone.utc)
    for status in ('held','empty','summary_unavailable'):
        assert m.append_current_routine(Context(),{'status':status})=={'status':status}
    assert not calls
    d={'status':'saved','daily':{'status':'completed','message':'저장된 주의','timeline':[{'slot':'evening','summary':'원래 안내'}]}}
    before=deepcopy(d)
    out=m.append_current_routine(Context(),d)
    assert len(calls)==1 and out['daily']['timeline'][0]==before['daily']['timeline'][0]
    assert out['daily']['message']=='저장된 주의'
    assert out['daily']['timeline'][2]['time_label']=='2026-12-04'

def test_missing_daily_can_still_show_real_routine(monkeypatch):
    from skin_engine.kb_preview import member_completion
    monkeypatch.setattr(member_completion,'_portfolio_snapshot',lambda ctx:(envelope(),[]))
    class Context:now=datetime(2026,12,3,16,tzinfo=timezone.utc)
    out=m.append_current_routine(Context(),{'status':'saved','daily':None})
    assert out['daily']['status']=='completed' and len(out['daily']['timeline'])==2


def test_catalog_uses_canonical_name_without_rewriting_saved_portfolio(monkeypatch):
    e = envelope()
    item = e['portfolio']['products'][0]
    item.update(match_source='catalog', name='브랜드 단품 클렌저 100ml 기획 (+리필)', option='본품')
    before = deepcopy(e)
    row = dict(brand='브랜드', name='단품 클렌저', unresolved_label='브랜드 제품 · 단품 확인 필요',
               original_names=['브랜드 단품 클렌저 100ml 기획 (+리필)'], original_options=['본품'])
    monkeypatch.setattr(m, 'load_catalog', lambda: {'records': {'p1': row}})
    assert m.routine_rows(e, '2026-12-04')[1]['summary'].startswith('1. 브랜드 단품 클렌저\n')
    assert e == before
    row['name'] = ''
    assert m.routine_rows(e, '2026-12-04')[1]['summary'].startswith('1. 브랜드 단품 클렌저 100ml\n')
    assert '단품 확인 필요' not in m.routine_rows(e, '2026-12-04')[1]['summary']
    assert e == before


@pytest.mark.parametrize('field,value', [('brand', '다른 브랜드'), ('name', '다른 처방'), ('option', '다른 옵션')])
def test_catalog_identity_conflicts_require_confirmation(monkeypatch, field, value):
    e = envelope()
    e['portfolio']['products'][0]['match_source'] = 'catalog'
    row = dict(brand='브랜드', name='단품', unresolved_label='확인 필요',
               original_names=['첫 제품'], original_options=[''])
    e['portfolio']['products'][0][field] = value
    monkeypatch.setattr(m, 'load_catalog', lambda: {'records': {'p1': row}})
    assert '제품 정보 확인 필요' in m.routine_rows(e, '2026-12-04')[1]['summary']


def test_catalog_failure_cannot_fall_back_to_stale_saved_names(monkeypatch):
    e = envelope()
    e['portfolio']['products'][0]['match_source'] = 'catalog'
    def missing():
        raise FileNotFoundError('canonical catalog')
    monkeypatch.setattr(m, 'load_catalog', missing)
    with pytest.raises(FileNotFoundError):
        m.routine_rows(e, '2026-12-04')
