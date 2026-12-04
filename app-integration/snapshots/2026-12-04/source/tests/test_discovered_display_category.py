from skin_engine.app_product_discovery_store import as_app_product,display_category
from skin_engine.product_discovery_catalog import ProductIdentity

def test_registered_sunscreen_exact_identity_and_option():
    product=ProductIdentity(brand='씨스터앤',name='에어핏 선크림',volume='50ml').product()
    assert product['id']=='found-bf925980690fe0749358f1b03e8cf213'
    assert display_category(product)=='sunscreen'
    shown=as_app_product(product)
    assert shown['category']=='sunscreen'
    assert shown['evidenceStatus']=='review_required'
    assert product['ingredients'] is None and product['category'] is None
    for patch in ({'id':'different'},{'brand':'멜릭서'},{'volume':'100ml'},{'variant':'리필'}):
        assert display_category({**product,**patch}) is None
