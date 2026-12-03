"""Search, registration and routine intake share the compiled product catalog.

Only public product text is indexed. Evidence eligibility is checked when a
candidate is returned; member authority and answers are never cached.
"""
from copy import deepcopy
from functools import lru_cache

from .canonical_catalog import raw_catalog, compact, decode
from .catalog_verification import verification_status, digest
from .product_fulfillment import is_catalog_entry_eligible
from .consumer_api import _catalog_provenance, _config, ConsumerAPIError
from .app_public_ingredient_disclosure import ingredient_disclosure


class MemberCatalog:
    def __init__(self, document):
        self.source_sha256 = digest(document)
        self.records = deepcopy(document['records'])
        # Records already belong to this registry; the engine shares those same
        # products instead of creating another mutable catalog copy.
        self.products = {pid: row['product'] for pid,row in self.records.items() if row['origin']!='discovered'}
        self.active_ids = frozenset(pid for pid,row in self.records.items() if row['active'])
        self._sheet_ids = frozenset(pid for pid,row in self.records.items() if row['origin']=='sheet')
        self._legacy_entries = {pid:row['history']['original_entry'] for pid,row in self.records.items()
                                if row['origin']=='legacy'}
        for pid,entry in self._legacy_entries.items():
            status=verification_status(entry)
            url,formulation=_catalog_provenance(entry['product'],status)
            self.products[pid]['evidence_status']=status
            self.products[pid]['source'].update(url=url,formulation_sha256=formulation)
            self.products[pid]['ingredient_disclosure']=ingredient_disclosure(entry,url,formulation)
        from .product_search import _enabled_brand_alias_map, load_rules
        self._brand_aliases = _enabled_brand_alias_map(load_rules())
        self._index = []
        for pid,row in self.records.items():
            if pid not in self.active_ids:continue
            name,brand=row['name'],row['brand']
            # Saved sales labels remain exact lookup aliases, never the output name.
            fields=tuple(dict.fromkeys(compact(v) for v in
                [name,brand+' '+name,*row['original_names'],
                 *(alias+' '+name.removeprefix(brand).strip() for alias in self._brand_aliases.get(brand,()))]))
            self._index.append((pid, fields))

    def _candidate(self, pid, include_ingredients, option=None):
        record=self.records[pid]
        row=dict(product_id=pid,brand=record['brand'],name=record['name'],
                 option=record['option'] if option is None else option,category=record['category'],
                 ingredient_evidence_status='review_required',recommendation_eligible=False,
                 requires_user_confirmation=True,source_url=None,provenance_hash=None)
        entry=self._legacy_entries.get(pid)
        disclosure=None
        if entry is not None:
            status=verification_status(entry)
            row.update(ingredient_evidence_status=status,recommendation_eligible=is_catalog_entry_eligible(entry))
            row['source_url'],row['provenance_hash']=_catalog_provenance(entry['product'],status)
            if include_ingredients:disclosure=ingredient_disclosure(entry,row['source_url'],row['provenance_hash'])
        if include_ingredients:
            row['ingredient_disclosure']=deepcopy(disclosure) if (disclosure and disclosure.get('observed_at')
                and row['source_url'] and row['ingredient_evidence_status'] in ('owner_verified','automation_verified')) else None
        return row

    def search(self, query, *, include_ingredients=True, limit=5):
        if not isinstance(query,str) or not compact(query):
            raise ConsumerAPIError('invalid_product_query','제품 검색어를 입력해 주세요.')
        if type(limit) is not int or limit<1:raise ValueError('Positive search limit required')
        result=dict(schema_version=_config()['request_schema_version'],auto_confirmed=False,candidates=[])
        if query in self.records:
            if query in self.active_ids:result['candidates']=[self._candidate(query,include_ingredients)]
            return result
        term=compact(query);words=tuple(compact(w) for w in query.split() if compact(w))
        ranked=[]
        for position,(pid,fields) in enumerate(self._index):
            rank=min(0 if term==field else 1 if term in field else 2 if all(w in field for w in words) else 3 for field in fields)
            if rank<3:ranked.append((rank,position,pid))
        if any(rank==0 for rank,_,_ in ranked):
            ranked=[item for item in ranked if item[0]==0]
        # Approximate matches are only suggestions; keep them behind exact matches.
        if not ranked:
            from .product_search import ProductSearchDocument, search_products
            documents=(ProductSearchDocument(product_id=pid,brand=self.records[pid]['brand'],
                product_name=self.records[pid]['name'],option=self.records[pid]['option'],evidence_ref='catalog:'+pid,
                category=self.records[pid]['category'] or '',brand_aliases=self._brand_aliases.get(self.records[pid]['brand'],()))
                for pid,_ in self._index)
            ranked=[(3,i,hit.candidate.product_id) for i,hit in enumerate(search_products(query,documents,limit=limit))]
        result['candidates']=[self._candidate(pid,include_ingredients) for _,_,pid in sorted(ranked)[:limit]]
        return result

    def inventory(self):
        return dict(active=len(self.active_ids),historical=len(self.products)-len(self.active_ids),
                    display_only=len(self.records)-len(self.products),
                    total_versions=len(self.products),legacy=len(self._legacy_entries),
                    active_sheet=len(self.active_ids & self._sheet_ids),source_sha256=self.source_sha256)

    def care_profile(self, product_id):
        product=self.products.get(product_id)
        return deepcopy(product.get('care_profile')) if product and product_id in self.active_ids else None


def from_source(source_catalog):
    from .member_catalog_identity import formula_catalog
    return _from_serialized(raw_catalog(),digest(formula_catalog(source_catalog)))


def current():
    raw=raw_catalog()
    return _from_serialized(raw,decode(raw)['source_catalog_digest'])


@lru_cache(maxsize=1)
def _from_serialized(raw, source_digest):
    document=decode(raw)
    if source_digest!=document['source_catalog_digest']:
        raise ValueError('Canonical catalog and reviewed source differ; rebuild the catalog')
    return MemberCatalog(document)


def connect(bridge):
    bridge.member_catalog=from_source(bridge._source_catalog)
    bridge.engine.catalog=bridge.member_catalog.products
    return bridge
