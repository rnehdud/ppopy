"""Request-bound public product catalog adapter; no session/search/image history."""
import json
from .app_public_data_api import PublicRequestDataApi
from .product_discovery_catalog import ProductIdentity,ProductDiscoveryError
from .product_search import _semantic_tokens,load_rules
from .config_loader import load

READ='SELECT catalog.app_public_discovered_products_read(CAST(:tokens AS jsonb)) AS products'
ADD='SELECT catalog.app_public_discovered_products_add(CAST(:products AS jsonb)) AS products'


def products_from_scalar(response):
    try:
        rows=response['records']
        if type(rows) is not list or len(rows)!=1 or type(rows[0]) is not list or len(rows[0])!=1 or set(rows[0][0])!={'stringValue'}:raise ValueError()
        raw=rows[0][0]['stringValue']
        if type(raw) is not str or len(raw.encode())>32768:raise ValueError()
        value=json.loads(raw)
        if type(value) is not list or len(value)>5:raise ValueError()
        seen=set()
        for p in value:
            if type(p) is not dict or set(p)!={'id','brand','name','variant','volume','country','formula_version','ingredients','category'} or p['ingredients'] is not None or p['category'] is not None:raise ValueError()
            identity=ProductIdentity(**{k:v for k,v in p.items() if k not in ('id','ingredients','category')})
            if identity.product_id!=p['id'] or p['id'] in seen:raise ValueError()
            seen.add(p['id'])
        return value
    except (KeyError,TypeError,ValueError):raise ProductDiscoveryError('product catalog response unconfirmed') from None


class PublicDiscoveredProductCatalog:
    def __init__(self,*,db,operation,authority):
        if type(db) is not PublicRequestDataApi or db._operation is not operation or db._purpose!='account' or not callable(authority):raise TypeError('existing public account DB and fresh admission required')
        self.db,self.operation,self.authority=db,operation,authority
    def search(self,query):
        from .product_discovery_catalog import text
        tokens=list(dict.fromkeys(_semantic_tokens(text(query),load_rules())))
        if not tokens or len(tokens)>20:raise ProductDiscoveryError('bounded product query required')
        self.operation.check()
        result=self.db.execute(READ,{'tokens':json.dumps(tokens,ensure_ascii=False)})
        try:return products_from_scalar(result)
        except ProductDiscoveryError:self.operation._quarantine();raise
    def add(self,product):return self.add_many([product])[0]
    def add_many(self,products):
        if type(products) is not list or len(products)>5 or any(type(p) is not ProductIdentity for p in products):raise ProductDiscoveryError('bounded structured products required')
        if not products:return []
        self.authority();self.operation.check()
        body=json.dumps([p.product() for p in products],ensure_ascii=False,separators=(',',':'))
        if len(body.encode())>32768:raise ProductDiscoveryError('bounded product batch required')
        tx=self.db.begin();uncertain=False
        try:
            response=self.db.execute(ADD,{'products':body},transaction_id=tx)
            try:
                stored=products_from_scalar(response)
                if [p['id'] for p in stored]!=[p.product_id for p in products]:raise ProductDiscoveryError('product insert acknowledgement mismatch')
            except ProductDiscoveryError:uncertain=True;self.operation._quarantine();raise
            self.operation.check();self.db.commit(tx)
            return stored
        except Exception:
            # DB transport quarantines uncertainty. Never guess/replay writes.
            if not uncertain and not self.db._poisoned:self.db.rollback(tx)
            raise


def display_category(p):
    """Exact reviewed catalog classification; never infer from name keywords."""
    from .canonical_catalog import load as catalog
    option = ' · '.join(v for v in (p['variant'], p['volume']) if v)
    row=catalog()['records'].get(p['id'])
    if (row and row['brand']==p['brand'] and p['name'] in [row['name'],*row['original_names']]
            and option in row['original_options']):
        return row['category']
    return None


def as_app_product(p):
    """Existing app ProductCandidate shape, absent ingredients stay absent."""
    return {'id':p['id'],'brand':p['brand'],'name':p['name'],'option':' · '.join(v for v in (p['variant'],p['volume']) if v),'evidenceStatus':'review_required','matchSource':'catalog',**({'category':display_category(p)} if display_category(p) else {})}


def label_transaction(registry, sql, parameters, decode):
    """Check admission and decoded acknowledgement before committing a single label operation."""
    registry.authority()
    db = registry.db
    tx = db.begin()
    try:
        response = db.execute(sql, parameters, transaction_id=tx)
        result = decode(response['records'][0][0])
        registry.operation.check()
        db.commit(tx)
        return result
    except Exception:
        if not db._poisoned and not registry.operation._uncertain:
            db.rollback(tx)
        raise


def claim_label(registry, product_id, claim):
    def decode(cell):
        value = json.loads(cell['stringValue'])
        if set(value) != {'claimed', 'label'} or type(value['claimed']) is not bool:
            raise ValueError('invalid label claim')
        return value
    return label_transaction(registry, 'SELECT catalog.app_product_label_claim(:pid,CAST(:claim AS uuid))',
                             {'pid':product_id, 'claim':claim}, decode)


def finish_label(registry, product_id, claim, label):
    return label_transaction(registry, 'SELECT catalog.app_product_label_finish(:pid,CAST(:claim AS uuid),CAST(:label AS jsonb))',
                             {'pid':product_id, 'claim':claim, 'label':json.dumps(label,ensure_ascii=False)},
                             lambda cell: cell['booleanValue'] is True)
