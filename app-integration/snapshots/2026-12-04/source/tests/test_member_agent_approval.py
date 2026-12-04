from copy import deepcopy
import pytest

from skin_engine.kb_preview.member_agent_approval import make_patch, validate_handoff, project_portfolio
from skin_engine.kb_preview.member_rounds import StaleReview


def fixture():
    row = dict(row_id='r1', product_id='one', product_version='v1', name='제품',
               schedule='both', site='face', frequency='7', order=1, paused=False)
    catalog = {'one': dict(id='one', name='제품', version='v1'),
               'two': dict(id='two', name='추가 제품', version='v2')}
    product = dict(id='one', brand='', name='제품', option='', match_source='catalog',
                   evidence_status='review_required', frequency='7', depletion_status='not_tracking',
                   source_url=None, provenance_hash=None, category='moisturizer')
    port = dict(version='1.3.0', products=[product], periods={'am':['one'], 'pm':['one']},
                weekly_plans={}, morning_water_only=True)
    return dict(request_id='test', expected_revision=2, routine=[row]), catalog, port


@pytest.mark.parametrize('action', ['keep', 'update', 'pause', 'remove', 'add'])
def test_all_actions_validate_and_preserve_owned_products(action):
    proposal, catalog, portfolio = fixture()
    choice = dict(action=action, row_id='r2' if action == 'add' else 'r1')
    if action in ('add','update'): choice.update(product_id='two' if action == 'add' else 'one', schedule='evening', frequency='7')
    patch = make_patch(proposal, [choice], catalog)
    assert validate_handoff(patch, proposal, catalog) == patch
    before = deepcopy(portfolio)
    out = project_portfolio(portfolio, patch, catalog, {'r1':'one'})
    assert portfolio == before and out['morning_water_only'] is True
    assert out['products'][0]['id'] == 'one'
    if action in ('pause','remove'): assert out['periods'] == {'am':[], 'pm':[]}
    if action == 'update': assert out['periods'] == {'am':[], 'pm':['one']}
    if action == 'add': assert out['periods'] == {'am':['one'], 'pm':['one','two']}


@pytest.mark.parametrize('value', [False, 1, 'true', None])
def test_boolean_approval_and_exact_server_diff(value):
    proposal, catalog, _ = fixture()
    patch = make_patch(proposal, [dict(action='keep', row_id='r1')], catalog)
    patch['explicit_user_approval'] = value
    with pytest.raises(ValueError): validate_handoff(patch, proposal, catalog)


def test_tampered_catalog_metadata_revision_and_weekday_loss_rejected():
    proposal, catalog, portfolio = fixture()
    patch = make_patch(proposal, [dict(action='update', row_id='r1', frequency='3')], catalog)
    bad = deepcopy(patch); bad['changes'][0]['after']['name'] = '공격자 제품'
    with pytest.raises(ValueError): validate_handoff(bad, proposal, catalog)
    bad = deepcopy(patch); bad['expected_revision'] += 1
    with pytest.raises(StaleReview): validate_handoff(bad, proposal, catalog)
    catalog['one']['version'] = 'new'
    with pytest.raises(StaleReview): project_portfolio(portfolio, patch, catalog, {'r1':'one'})
    catalog['one']['version'] = 'v1'
    portfolio['weekly_plans']['one'] = {'mode':'weekdays', 'am':[1,3], 'pm':[5]}
    with pytest.raises(ValueError, match='요일'): project_portfolio(portfolio, patch, catalog, {'r1':'one'})
    unchanged = make_patch(proposal, [dict(action='keep', row_id='r1')], catalog)
    assert project_portfolio(portfolio, unchanged, catalog, {'r1':'one'})['weekly_plans'] == portfolio['weekly_plans']


def test_duplicate_and_second_invalid_change_never_mutate_input():
    proposal, catalog, portfolio = fixture()
    before = deepcopy((proposal, catalog, portfolio))
    with pytest.raises(ValueError): make_patch(proposal, [dict(action='pause',row_id='r1')]*2, catalog)
    with pytest.raises(ValueError): make_patch(proposal, [dict(action='pause',row_id='r1'), dict(action='remove',row_id='absent')], catalog)
    assert (proposal,catalog,portfolio) == before


def test_two_additions_cannot_alias_the_same_product_and_weekdays_are_never_invented():
    proposal, catalog, portfolio = fixture()
    choices = [dict(action='add',row_id=row,product_id='two',schedule='evening',frequency='3') for row in ('new1','new2')]
    with pytest.raises(ValueError, match='Duplicate'): make_patch(proposal, choices, catalog)
    patch = make_patch(proposal, choices[:1], catalog)
    with pytest.raises(ValueError, match='요일'): project_portfolio(portfolio, patch, catalog, {'r1':'one'})
    assert portfolio['weekly_plans'] == {}
