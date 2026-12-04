import copy,io,json,sqlite3
from unittest.mock import Mock
import pytest
from pathlib import Path
from skin_engine.product_discovery_catalog import (DevelopmentProductCatalog,ProductIdentity,ProductDiscoveryService,ProductDiscoveryError,grounded_identity,image_identity_request)

# Synthetic public product facts, never a real product claim or user record.
def resolution(name='합성 수분크림',volume='50ml',**extra):
    return dict(identity=dict(brand='합성 브랜드',name=name,volume=volume,**extra),source_url='https://public-product.example/products/test',source_title='합성 브랜드 '+name+' '+str(volume or ''),source_text='합성 제품 표시: '+str(volume or ''),single_product=True)
@pytest.fixture
def catalog(tmp_path):return DevelopmentProductCatalog(sqlite3.connect(tmp_path/'development-products.sqlite3'))
def service(catalog,resolve):return ProductDiscoveryService(registry=catalog,search_existing=lambda q:[],resolve_public=resolve)

def test_found_product_is_added_once_and_reused_without_second_provider_or_query_log(catalog):
    resolver=Mock(return_value=[resolution()]);s=service(catalog,resolver)
    first=s.find('합성 수분크림');second=s.find('합성 수분크림')
    assert first['action']=='catalog_added' and second['action']=='reused_discovery'
    assert first['products']==second['products'];resolver.assert_called_once()
    p=first['products'][0];assert p['ingredients'] is None and p['category'] is None
    assert set(p)=={'id','brand','name','variant','volume','country','formula_version','ingredients','category'}
    assert catalog.db.execute('SELECT count(*) FROM discovered_product').fetchone()[0]==1
    tables=catalog.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    assert tables==[('discovered_product',)]
    raw=catalog.db.execute('SELECT facts FROM discovered_product').fetchone()[0]
    assert all(v not in raw for v in ('https://','source_','user_id','participant','query','image','reviewer','provenance'))

def test_existing_product_is_reused_without_model_or_duplicate(catalog):
    existing={'id':'original-1','name':'기존 제품'};resolve=Mock()
    s=ProductDiscoveryService(registry=catalog,search_existing=lambda q:[existing],resolve_public=resolve)
    assert s.find('기존 제품')['products']==[existing];resolve.assert_not_called()
    assert catalog.db.execute('SELECT count(*) FROM discovered_product').fetchone()[0]==0

@pytest.mark.parametrize('change',[{'source_title':'다른 제품 이름'},{'single_product':False},{'source_url':'file:///etc/passwd'},{'source_text':'없는 용량','source_title':'합성 브랜드 합성 수분크림'},{'identity':{'brand':'합성 브랜드','name':'합성 수분크림','ingredients':'invented'}}])
def test_unresolved_fact_or_bundle_is_not_inserted(catalog,change):
    r={**resolution(),**change};out=service(catalog,lambda q:[r]).find('합성 수분크림')
    assert out['action']=='needs_product_information' and out['unresolved']==1
    assert catalog.db.execute('SELECT count(*) FROM discovered_product').fetchone()[0]==0

def test_missing_ingredients_do_not_require_human_approval_and_independent_products_continue(catalog):
    good=resolution();bad={**resolution(name='다른 제품'),'single_product':False}
    out=service(catalog,lambda q:[good,bad]).find('합성 수분크림')
    assert out['action']=='catalog_added' and len(out['products'])==1 and out['unresolved']==1
    assert out['products'][0]['ingredients'] is None

def test_exact_variants_and_formulas_remain_distinct(catalog):
    rows=[ProductIdentity('브랜드','합성 선크림',volume='50ml',country='KR',formula_version='v1'),ProductIdentity('브랜드','합성 선크림',volume='30ml',country='KR',formula_version='v1'),ProductIdentity('브랜드','합성 선크림',volume='50ml',country='KR',formula_version='v2')]
    assert len({r['id'] for r in catalog.add_many(rows)})==3
    assert len(catalog.search('합성 선크림'))==3

def test_idempotent_normalized_identity_does_not_replace_original_display(catalog):
    first=catalog.add(ProductIdentity('브랜드','합성 크림',volume='50 ml'))
    second=catalog.add(ProductIdentity('브랜드','합성   크림',volume='50ml'))
    assert first==second and second['volume']=='50 ml'

def test_ambiguous_products_are_choices_and_are_not_added_to_member_possessions(catalog):
    out=service(catalog,lambda q:[resolution('합성 크림 A'),resolution('합성 크림 B')]).find('합성 크림')
    assert out['needs_choice'] and len(out['products'])==2
    assert not any('member' in r[0] for r in catalog.db.execute("SELECT name FROM sqlite_master WHERE type='table'"))

def test_image_clue_alone_never_creates_product(catalog):
    identify=Mock(return_value=dict(brand='합성 브랜드',product_name='합성 수분크림',variant=None,volume='50ml'))
    s=ProductDiscoveryService(registry=catalog,search_existing=lambda q:[],resolve_public=lambda q:[],identify_image=identify)
    assert s.find_image(b'synthetic product photo')['action']=='needs_product_information'
    identify.assert_called_once_with(b'synthetic product photo')
    assert catalog.db.execute('SELECT count(*) FROM discovered_product').fetchone()[0]==0

def test_image_to_lookup_to_catalog_to_reopen_is_actual_service_sequence_with_mocked_providers(catalog):
    image=b'synthetic product photo';identify=Mock(return_value=dict(brand='합성 브랜드',product_name='합성 수분크림',variant=None,volume=None));resolve=Mock(return_value=[resolution()])
    s=ProductDiscoveryService(registry=catalog,search_existing=lambda q:[],resolve_public=resolve,identify_image=identify)
    one=s.find_image(image);two=s.find('합성 수분크림')
    assert one['products']==two['products'] and one['action']=='catalog_added' and two['action']=='reused_discovery'
    assert identify.call_count==resolve.call_count==1
    db_text=' '.join(r[0] for r in catalog.db.execute('SELECT facts FROM discovered_product'))
    assert 'synthetic product photo' not in db_text

def test_unclear_image_or_unavailable_provider_does_not_create_records(catalog):
    s=ProductDiscoveryService(registry=catalog,search_existing=lambda q:[],resolve_public=lambda q:[],identify_image=lambda image:dict(brand=None,product_name=None,variant=None,volume=None))
    assert s.find_image(b'x')['action']=='needs_clearer_image'
    with pytest.raises(ProductDiscoveryError,match='not connected'):service(catalog,lambda q:[]).find_image(b'x')

def test_provider_failure_is_not_retried_or_claimed_as_empty(catalog):
    resolve=Mock(side_effect=TimeoutError('synthetic timeout'))
    with pytest.raises(TimeoutError):service(catalog,resolve).find('합성 수분크림')
    resolve.assert_called_once();assert catalog.search('합성')==[]

def test_actual_request_has_image_input_and_no_search_or_user_data():
    body=image_identity_request((Path(__file__).parent/'fixtures/product_discovery_pixel.jpg').read_bytes())
    assert body['store'] is False and len(body['input'])==1
    content=body['input'][0]['content'];assert content[1]['type']=='input_image' and content[1]['image_url'].startswith('data:image/jpeg;base64,')
    assert 'tools' not in body and set(body['text']['format']['schema']['properties'])=={'brand','product_name','variant','volume'}
    json.dumps(body)

@pytest.mark.parametrize('image',[b'not a JPEG',b'\xff\xd8\xff\xd9'])
def test_bad_photos_rejected_before_dispatch(image):
    with pytest.raises((ProductDiscoveryError,ValueError)):image_identity_request(image)

@pytest.mark.parametrize('query',['user@example.com','010-1234-5678','https://private.example/'])
def test_non_product_query_rejected_before_provider_or_storage(catalog,query):
    resolve=Mock()
    with pytest.raises(ProductDiscoveryError):service(catalog,resolve).find(query)
    resolve.assert_not_called()

from skin_engine.product_discovery_catalog import ProductImageIdentifier,parse_image_identity_response

def model_response(identity=None):
    return {'status':'completed','model':'gpt-6-luna','output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(identity or dict(brand='합성 브랜드',product_name='합성 수분크림',variant=None,volume=None))}]}]}

def test_image_adapter_admits_once_and_settles_only_a_confirmed_model_output():
    send=Mock(return_value=model_response());admit=Mock(return_value=object());settle=Mock()
    infer=ProductImageIdentifier(send=send,admit=admit,settle=settle)
    assert infer((Path(__file__).parent/'fixtures/product_discovery_pixel.jpg').read_bytes())['brand']=='합성 브랜드'
    send.assert_called_once();admit.assert_called_once();settle.assert_called_once()
    assert send.call_args[0][0]['input'][0]['content'][1]['type']=='input_image'

def test_unconfirmed_image_transport_is_not_retried_or_settled():
    send=Mock(side_effect=TimeoutError());admit=Mock(return_value=object());settle=Mock()
    infer=ProductImageIdentifier(send=send,admit=admit,settle=settle)
    with pytest.raises(TimeoutError):infer((Path(__file__).parent/'fixtures/product_discovery_pixel.jpg').read_bytes())
    send.assert_called_once();admit.assert_called_once();settle.assert_not_called()

@pytest.mark.parametrize('payload',[
 {'status':'incomplete','model':'gpt-6-luna','output':[]},
 {'status':'completed','model':'unexpected','output':[]},
 {'status':'completed','model':'gpt-6-luna','output':[{'type':'message','content':[{'type':'refusal'}]}]},
 model_response({'brand':'합성 브랜드','product_name':'합성 제품','variant':None,'volume':None,'ingredients':'invented'}),
 model_response({'brand':'user@example.com','product_name':'합성 제품','variant':None,'volume':None})
])
def test_model_bad_references_refusals_private_data_and_invented_fields_fail(payload):
    with pytest.raises(ProductDiscoveryError):parse_image_identity_response(payload)

def test_conflict_rolls_back_the_entire_new_batch_and_preserves_existing_rows(catalog):
    old=ProductIdentity('합성 브랜드','기존 제품');corrupt={**old.product(),'name':'상충 자료'}
    catalog.db.execute('INSERT INTO discovered_product VALUES(?,?)',(old.product_id,json.dumps(corrupt)));catalog.db.commit()
    with pytest.raises(ProductDiscoveryError,match='conflict'):catalog.add_many([ProductIdentity('합성 브랜드','새 제품'),old])
    assert catalog.db.execute('SELECT count(*) FROM discovered_product').fetchone()[0]==1
    assert json.loads(catalog.db.execute('SELECT facts FROM discovered_product').fetchone()[0])==corrupt

def test_excessive_batch_and_private_source_are_rejected(catalog):
    with pytest.raises(ProductDiscoveryError,match='bounded'):catalog.add_many([ProductIdentity('합성','제품'+str(i)) for i in range(6)])
    for url in ['https://127.0.0.1/product','https://private.internal/product','https://user:password@example.org/product']:
        with pytest.raises(ProductDiscoveryError,match='public product'):grounded_identity(ProductIdentity('합성','제품'),source_url=url,source_title='합성 제품',source_text='',single_product=True)

@pytest.mark.parametrize('content',[[None],[7],[],[{'type':'output_text','text':'{"brand":"A","brand":"B","product_name":null,"variant":null,"volume":null}'}]])
def test_malformed_content_and_duplicate_fields_are_rejected(content):
    p=model_response();p['output'][0]['content']=content
    with pytest.raises(ProductDiscoveryError):parse_image_identity_response(p)

def test_model_resolution_reuses_the_identified_existing_product_instead_of_duplicating_it(catalog):
    original=dict(id='original-existing',brand='합성 브랜드',name='합성 수분크림 50ml',option='50ml')
    def existing(q):return [] if q=='오인식 검색어' else [original]
    resolver=Mock(return_value=[resolution()]);s=ProductDiscoveryService(registry=catalog,search_existing=existing,resolve_public=resolver)
    out=s.find('오인식 검색어')
    assert out['products']==[original] and out['action']=='reused_existing_after_resolution'
    assert catalog.db.execute('SELECT count(*) FROM discovered_product').fetchone()[0]==0


@pytest.mark.parametrize('printed', ['150ml', '0.50ml', '50ml + 리필 50ml'])
def test_different_or_promotion_size_is_not_single_item_evidence(catalog, printed):
    row = resolution()
    row.update(source_title='합성 브랜드 합성 수분크림 ' + printed, source_text=printed)
    result = service(catalog, lambda _: [row]).ingest([row])
    assert result['unresolved'] == 1 and result['products'] == []


@pytest.mark.parametrize('option', ['150ml', '0.50ml', '50ml + 리필 50ml'])
def test_existing_offer_is_not_reused_for_distinct_standalone_size(catalog, option):
    other = dict(id='other', brand='합성 브랜드', name='합성 수분크림', option=option)
    lookup = ProductDiscoveryService(registry=catalog, search_existing=lambda _: [other], resolve_public=lambda _: [])
    result = lookup.ingest([resolution()])
    assert result['action'] == 'catalog_added'
    assert result['products'][0]['volume'] == '50ml'


def test_english_photo_identity_reuses_korean_catalog_and_preserves_unknown_size(catalog):
    rows = [
        dict(id='catalog-200', brand='라운드랩', name='라운드랩 1025 독도 로션 200ml', option='200ml'),
        dict(id='catalog-400', brand='라운드랩', name='라운드랩 1025 독도 로션 400ml', option='400ml'),
    ]
    lookup = Mock(return_value=rows)
    service = ProductDiscoveryService(registry=catalog, search_existing=lookup, resolve_public=Mock())
    identity = dict(brand='ROUND LAB', name='1025 Dokdo Lotion', volume=None)
    resolved = dict(identity=identity, source_url='https://public-product.example/dokdo',
                    source_title='ROUND LAB 1025 Dokdo Lotion', source_text='', single_product=True)
    result = service.ingest([resolved])
    assert result['products'] == rows
    assert result['needs_choice'] is True
    assert catalog.db.execute('SELECT count(*) FROM discovered_product').fetchone()[0] == 0
    lookup.assert_called_once_with('라운드랩 1025 독도 로션')
    resolved['identity']['volume'] = '400ml'
    resolved['source_text'] = '400ml'
    assert service.ingest([resolved])['products'] == [rows[1]]
    resolved['identity']['country'] = 'US'
    resolved['source_text'] = '400ml US'
    # A named country/formula cannot acquire a domestic catalog version.
    assert service.ingest([resolved])['action'] == 'catalog_added'


def test_photo_lookup_clue_reuses_catalog_but_cannot_create_product_facts():
    from unittest.mock import Mock
    clue=dict(brand='ROUND LAB',name='1025 Dokdo Lotion',variant=None,volume=None,country=None,formula_version=None)
    rows=[dict(id='original-400',brand='라운드랩',name='1025 독도 로션 400ml',option='400ml',category='lotion')]
    registry=Mock();registry.add_many.return_value=[]
    service=ProductDiscoveryService(registry=registry,search_existing=lambda _:rows,resolve_public=lambda _:[])
    assert service.ingest([{'catalog_lookup':clue}])['products']==rows
    registry.add_many.assert_called_once_with([])
    for changed in ({'name':'1025 Dokdo Toner'},{'brand':'other'},{'volume':'200ml'},{'country':'US'},{'formula_version':'new'}):
        registry.reset_mock()
        out=service.ingest([{'catalog_lookup':{**clue,**changed}}])
        assert out['products']==[] and out['unresolved']==1
        registry.add_many.assert_called_once_with([])


def test_photo_label_short_name_and_brand_prefix_use_same_canonical_identity():
    from skin_engine.product_discovery_catalog import _catalog_identity
    for brand,name in [('ROUND LAB','ROUND LAB 1025 Dokdo Lotion'),('라운드랩','독도 로션'),('라운드랩','라운드랩 1025 독도 로션')]:
        found=_catalog_identity(ProductIdentity(brand=brand,name=name))
        assert (found.brand,found.name)==('라운드랩','1025 독도 로션')
    other=_catalog_identity(ProductIdentity(brand='라운드랩',name='독도 토너'))
    assert other.name=='독도 토너'
