import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import pytest

from skin_engine.config_loader import load
from skin_engine.product_discovery_catalog import ProductDiscoveryError
from skin_engine.product_discovery_protocol import discovery_request, completed_discovery_response, resolved_products
from skin_engine.app_product_discovery_route import parse_discovery_event, discovery_policy

NOW = datetime(2026, 11, 15, tzinfo=timezone.utc)
PHOTO = Path(__file__).parent / 'fixtures/product_discovery_pixel.jpg'


def payload():
    row = dict(brand='합성', name='수분크림', variant=None, volume='50ml', country=None, formula_version=None,
               source_url='https://example.org/product', source_title='합성 수분크림 50ml', source_text='합성 수분크림 50ml', single_product=True)
    return dict(model=load('app_product_discovery_review')['model'], status='completed', service_tier='default',
        usage=dict(input_tokens=1000, output_tokens=100, total_tokens=1100), output=[
            dict(type='web_search_call', status='completed', action=dict(type='search', sources=[dict(url=row['source_url'])])),
            dict(type='message', role='assistant', status='completed', content=[dict(type='output_text', text=json.dumps(dict(products=[row])))])])


def test_one_actual_image_and_web_request_not_ocr_or_second_model_round_trip():
    body=json.loads(discovery_request(image=PHOTO.read_bytes()))
    assert body['tools']==[{'type':'web_search'}] and body['max_tool_calls']==1
    assert body['store'] is False and body['reasoning']=={'effort':'none'}
    assert body['input'][0]['content'][1]['image_url']=='data:image/jpeg;base64,'+base64.b64encode(PHOTO.read_bytes()).decode()
    assert not {'user','metadata','conversation','previous_response_id'} & body.keys()
    assert json.loads(discovery_request(query='씨스터앤 선크림'))['input'][0]['content'][0]['type']=='input_text'


@pytest.mark.parametrize('args',[{},dict(query='제품',image=b'bad'),dict(query='내 피부 알레르기 있어요'),dict(image=b'bad'),dict(query='person@example.org')])
def test_invalid_input_cannot_reach_provider(args):
    with pytest.raises(ValueError):discovery_request(**args)


def test_usage_and_semantic_validation_are_separate_and_sources_transient():
    raw=payload(); parsed,usage=completed_discovery_response(json.dumps(raw).encode(),now=NOW)
    assert usage==raw['usage']; assert len(resolved_products(parsed))==1
    row=json.loads(raw['output'][1]['content'][0]['text'])['products'][0]
    row['source_url']='https://invented.example.org/product'
    raw['output'][1]['content'][0]['text']=json.dumps(dict(products=[row]))
    assert completed_discovery_response(json.dumps(raw).encode(),now=NOW)[1]==usage
    assert resolved_products(raw)==[]


@pytest.mark.parametrize('kind',['model','status','usage','refusal','extra_source_field'])
def test_bad_completion_or_product_does_not_become_catalog_fact(kind):
    raw=payload()
    if kind=='model':raw['model']='invented-model'
    elif kind=='status':raw['status']='incomplete'
    elif kind=='usage':raw['usage']['total_tokens']=3
    elif kind=='refusal':raw['output'][1]['content']=[dict(type='refusal',refusal='no')]
    else:
        row=json.loads(raw['output'][1]['content'][0]['text'])['products'][0];row['ingredients']=['invented']
        raw['output'][1]['content'][0]['text']=json.dumps(dict(products=[row]))
    with pytest.raises(ValueError):
        parsed,_=completed_discovery_response(json.dumps(raw).encode(),now=NOW);resolved_products(parsed)


def test_discovery_stays_closed_without_explicit_shared_budget_activation():
    assert discovery_policy()[1] is False


def test_metadata_and_comments_cannot_enter_image_request():
    raw=PHOTO.read_bytes()
    for marker in (b'\xff\xe1',b'\xff\xfe'):
        with pytest.raises(ValueError):discovery_request(image=raw[:2]+marker+b'\x00\x04ab'+raw[2:])


def test_wire_accepts_exact_product_image_scope_and_rejects_hidden_extra_inputs():
    p=load('app_product_discovery_review')
    body=dict(version=p['version'],request_id='a7d492c9-2898-45ee-bfc7-aec27f732bb0',image_scope=p['image_scope'],image_base64=base64.b64encode(PHOTO.read_bytes()).decode())
    event=dict(headers={'Authorization':'Bearer '+'a'*40},body=json.dumps(body))
    assert parse_discovery_event(event)[2]=={'image':PHOTO.read_bytes()}
    body['skin_answers']={'dryness':True};event['body']=json.dumps(body)
    with pytest.raises(ValueError):parse_discovery_event(event)
    body.pop('skin_answers');body['image_scope']='full_user_photo';event['body']=json.dumps(body)
    with pytest.raises(ValueError):parse_discovery_event(event)


def test_photo_catalog_clue_remains_lookup_only_when_web_identity_is_unavailable():
    raw=payload()
    clue=dict(brand='ROUND LAB',name='1025 Dokdo Lotion',variant=None,volume=None,country=None,formula_version=None)
    raw['output'][1]['content'][0]['text']=json.dumps(dict(products=[],catalog_lookup=clue))
    assert resolved_products(raw)==[{'catalog_lookup':clue}]
    raw['output'][1]['content'][0]['text']=json.dumps(dict(products=[],catalog_lookup={**clue,'ingredients':['invented']}))
    with pytest.raises(ValueError):resolved_products(raw)


def test_grounded_source_is_preferred_to_a_photo_clue():
    raw=payload();value=json.loads(raw['output'][1]['content'][0]['text'])
    value['catalog_lookup']=dict(brand='other',name='wrong',variant=None,volume=None,country=None,formula_version=None)
    raw['output'][1]['content'][0]['text']=json.dumps(value)
    assert 'identity' in resolved_products(raw)[0]


@pytest.mark.parametrize('action',[{}, {'type':'open_page'}, {'type':'search','sources':None}])
def test_missing_web_sources_can_only_reuse_catalog_clue(action):
    raw=payload();raw['output'][0]['action']=action
    value=json.loads(raw['output'][1]['content'][0]['text'])
    clue=dict(brand='ROUND LAB',name='1025 Dokdo Lotion',variant=None,volume=None,country=None,formula_version=None)
    value['catalog_lookup']=clue
    raw['output'][1]['content'][0]['text']=json.dumps(value)
    assert resolved_products(raw)==[{'catalog_lookup':clue}]
    value['catalog_lookup']=None
    raw['output'][1]['content'][0]['text']=json.dumps(value)
    assert resolved_products(raw)==[]


def test_search_preamble_does_not_discard_final_structured_product():
    raw=payload()
    raw['output'].insert(0,dict(type='message',role='assistant',status='completed',content=[dict(type='output_text',text='I will look for this product.')]))
    rows=resolved_products(raw)
    assert len(rows)==1 and rows[0]['identity']['name']=='수분크림'
    raw['output'].append(dict(type='message',role='assistant',status='completed',content=[dict(type='refusal',refusal='no')]))
    with pytest.raises(ValueError):resolved_products(raw)


@pytest.mark.parametrize('calls',[[], [dict(type='web_search_call',status='in_progress')], [dict(type='web_search_call',status='completed'),dict(type='web_search_call',status='completed')]])
def test_photo_clue_can_read_catalog_without_one_completed_web_search(calls):
    raw=payload();message=raw['output'][1];value=json.loads(message['content'][0]['text'])
    clue=dict(brand='ROUND LAB',name='1025 Dokdo Lotion',variant=None,volume=None,country=None,formula_version=None)
    value['catalog_lookup']=clue;message['content'][0]['text']=json.dumps(value);raw['output']=calls+[message]
    assert resolved_products(raw)==[{'catalog_lookup':clue}]
    value['catalog_lookup']=None;message['content'][0]['text']=json.dumps(value)
    assert resolved_products(raw)==[]  # no web sources can create new facts


def test_photo_request_can_identify_for_catalog_without_external_web_lookup():
    assert json.loads(discovery_request(image=PHOTO.read_bytes()))['tool_choice']=='auto'
    assert json.loads(discovery_request(query='씨스터앤 선크림'))['tool_choice']=='required'
