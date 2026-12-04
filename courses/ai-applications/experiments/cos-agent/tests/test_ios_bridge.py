from copy import deepcopy
import json

import pytest

from beauty_agent.ios_bridge import adapt_ios_context, FORBIDDEN_FIELDS
from beauty_agent.v3_contracts import SLMRequest


def sample():
    return {'context_as_of':'2026-12-03T00:30:00+09:00', 'context':{
        'schema':'synthetic-field-context-v1', 'portfolio_revision':4,
        'routine':[{'row_id':'r1','product_id':'P1','product_version':'v1',
                    'schedule':'morning','site':'face','frequency':{'raw_value':'3'}}],
        'uses':[{'id':'r1~morning','product_id':'P1','session':'morning','site':'face'}],
        'facts':{
            'r1~morning|method.friction':{'field':'method.friction','scope':'r1~morning',
                'state':'known','value':'gentle','source':'user_report','reused':True,
                'observed_at':'2026-12-01T15:30:00Z','reference':'sha256:synthetic'},
            'r1~morning|method.drying':{'field':'method.drying','state':'skipped',
                'value':'skipped','source':'user_report','nonresponse_reason':'skipped'},
        },
    }}


def forbidden_keys(value):
    if isinstance(value, dict):
        return (set(value) & FORBIDDEN_FIELDS) | set().union(set(), *(forbidden_keys(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(set(), *(forbidden_keys(v) for v in value))
    return set()


def test_factual_projection_scope_provenance_kst_and_no_mutation():
    raw=sample();before=deepcopy(raw)
    mapped=adapt_ios_context(raw)
    assert raw==before
    report=mapped['user_context']['previous_reports'][0]
    assert report['days_ago']==1  # UTC Dec 1 15:30 is KST Dec 2.
    assert report['scope']=='r1~morning' and report['reference']=='sha256:synthetic'
    skipped=mapped['confirmed_observations']['r1~morning|method.drying']
    assert skipped.state=='unknown' and not skipped.confirmed_by_user
    assert mapped['user_context']['current_reports'][0]['nonresponse_reason']=='skipped'
    assert mapped['user_context']['selected_routine'][0]['frequency']['raw_value']=='3'


@pytest.mark.parametrize('key', sorted(FORBIDDEN_FIELDS))
def test_decisions_never_enter_adapter_or_slm_request(key):
    raw=sample();raw[key]={'secret':'MUST_NOT_LEAK'};raw['context'][key]={'secret':'MUST_NOT_LEAK'}
    raw['context']['routine'][0]['frequency'][key]={'secret':'MUST_NOT_LEAK'}
    raw['context']['facts']['r1~morning|method.friction'][key]='MUST_NOT_LEAK'
    mapped=adapt_ios_context(raw)
    request=SLMRequest(mode='solution',**mapped).model_dump(mode='json')
    assert not forbidden_keys(request)
    assert 'MUST_NOT_LEAK' not in json.dumps(request)


@pytest.mark.parametrize('state',['unknown','skipped','declined','conflicting'])
def test_nonresponses_are_never_confirmed(state):
    raw=sample();raw['context']['facts']['r1~morning|method.drying'].update(state=state,value=state)
    mapped=adapt_ios_context(raw)
    slot=mapped['confirmed_observations']['r1~morning|method.drying']
    assert slot.state!='known' and not slot.confirmed_by_user


def test_catalog_verification_is_server_owned_and_version_exact():
    raw=sample();raw['context']['routine'][0]['verified']=True
    assert adapt_ios_context(raw)['product_evidence'][0]['status']=='unknown'
    catalog={'P1':{'version':'v2','verified':True,'role':'moisturizer'}}
    assert adapt_ios_context(raw,catalog=catalog)['product_evidence'][0]['status']=='unknown'
    catalog['P1']['version']='v1'
    assert adapt_ios_context(raw,catalog=catalog)['product_evidence'][0]['status']=='verified'


def test_two_scopes_never_overwrite_each_other():
    raw=sample();raw['context']['facts']['r2~morning|method.friction']={
        'field':'method.friction','state':'known','value':'strong','source':'user_report'}
    mapped=adapt_ios_context(raw)
    assert 'r1~morning|method.friction' not in mapped['confirmed_observations']
    assert mapped['user_context']['previous_reports'][0]['value']=='gentle'
    assert mapped['confirmed_observations']['r2~morning|method.friction'].value=='strong'


def test_missing_as_of_is_rejected_not_fabricated():
    raw=sample();raw.pop('context_as_of')
    with pytest.raises(ValueError):adapt_ios_context(raw)


def test_draft_identity_and_turn_receipt_without_decision_fields():
    raw=sample();raw['draft']={'portfolio_revision':4,'rows':[{'id':'r1','product_id':'P1'}]}
    raw['turn']={'operation_ref':'synthetic-operation','step':3,'status':'completed',
                 'display':{'recommendation':{'secret':'DROP'}}}
    mapped=adapt_ios_context(raw)
    assert mapped['user_context']['ios_turn']['step']==3
    assert 'DROP' not in str(mapped)
    raw['draft']['portfolio_revision']=5
    with pytest.raises(ValueError):adapt_ios_context(raw)


@pytest.mark.parametrize('change',[{'context_as_of':'invalid-date'},
                                  {'draft':{'portfolio_revision':4,'rows':[]}}])
def test_invalid_context_or_draft_rejected(change):
    with pytest.raises(ValueError):adapt_ios_context({**sample(),**change})
