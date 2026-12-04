"""Compile the ONE application catalog offline; never rewrite source evidence.

The old catalog files are import/history inputs, not runtime alternatives.
Ambiguous offers remain resolvable for history but are not new single products.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZipFile

from skin_engine.canonical_catalog import RESOURCE, SCHEMA, compact, decode
from skin_engine.catalog_verification import digest
from skin_engine.kb_preview.release_catalog import _parse_catalog
from skin_engine.member_sheet_catalog import _catalog_bytes
from skin_engine.member_catalog_identity import formula_catalog

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'skin_engine/config'
DEFAULT_SOURCE = None
OFFER = re.compile(r'기획|증정|세트|(?<![A-Za-z0-9])\d+\s*(?:ml|mL|g)\s*\+\s*\d|(?<![A-Za-z0-9])\d+\+\d+\s*(?:ml|mL|g)|단품\s*/|\d\s*종\s*(?:택|기프트)')


def read(path):
    return json.loads(path.read_bytes())


def compile_catalog(source, compiled, active, history, *, inputs=None, include_display_sources=True):
    """Explicit inputs also allow isolated synthetic package tests."""
    legacy, catalog_hash, original = _parse_catalog(json.dumps(source, ensure_ascii=False, sort_keys=True).encode())
    sheets, _ = _catalog_bytes(json.dumps(active).encode(), json.dumps(history).encode())
    if legacy.keys() & sheets.keys():
        raise ValueError('Catalog identity collision')
    built = {e['product']['product_id']: e for e in compiled['products']}
    projections = compiled.get('single_product_display_names', {})
    if projections.get('rejected'):
        raise ValueError('Rejected single product evidence')
    names = deepcopy(projections.get('names', {}))
    rejected_links=[]
    # An existing import report is a candidate link, not sufficient proof. Recheck
    # the actual listing ID and every ordered token before adopting its single name.
    for link in compiled.get('legacy_offer_candidates_linked', []):
        pid=link['legacy_product_id'];left=built.get(pid);right=built.get(link['source_product_id'])
        if pid in names:continue
        if not left or not right:raise ValueError('Missing linked product evidence')
        lp,rp=left['product'],right['product']
        tokens=lambda e:[i['token_raw'].strip() for i in e['ingredients_raw']]
        listing=link['same_listing_goods_number']
        if (lp['name']!=link['old_offer_name'] or rp['name']!=link['single_product_name']
                or listing not in str(lp.get('source_url'))
                or listing not in json.dumps(rp.get('sheet_source',{}),ensure_ascii=False)):
            raise ValueError('Linked single product evidence changed: '+pid)
        if not tokens(left) or tokens(left)!=tokens(right):
            rejected_links.append(dict(product_id=pid,reason='ordered_raw_tokens_differ',source_product_id=rp['product_id']))
            continue
        names[pid]=dict(name=rp['name'],original_name=lp['name'],evidence='same_listing_exact_ordered_tokens',
                       source_product_id=rp['product_id'],formula_version_confirmed=False)
    types = read(CONFIG / 'routine_display_product_types.json')['types']
    schedule = read(CONFIG / 'routine_schedule_role_labels.json')['roles']
    display = read(CONFIG / 'routine_display_catalog.json') if include_display_sources else {'products':[]}
    old_display={p['id']:p for p in display['products']}
    records = {}
    for pid, product in (legacy | sheets).items():
        sheet = (active | history).get(pid)
        entry = next((e for e in source['products'] if e['product']['product_id'] == pid), None)
        old_name = product['name']
        projected = names.get(pid)
        if projected and projected['original_name'] != old_name:
            raise ValueError('Single product name evidence mismatch: ' + pid)
        name = projected['name'] if projected else old_name
        name_status = 'unresolved_offer' if OFFER.search(name) else 'single'
        if name_status != 'single':
            name = None
        product = deepcopy(product)
        product['name'] = name or (product['brand'] + ' 제품 · 단품 확인 필요')
        base = pid.rsplit('-', 1)[0] if sheet else pid
        current = built.get(base, {}).get('product', {})
        # Care metadata is version-bound and does not change original formula IDs.
        if current.get('care_profile') and (not sheet or pid in active):
            profile = deepcopy(current['care_profile'])
            expected = sheet['version'] if sheet else current.get('normalized_ingredient_hash')
            if profile['formula_version'] != expected:
                raise ValueError('Care metadata version mismatch: ' + pid)
            product['care_profile'] = profile
        form = (entry or {}).get('product', {}).get('form') or ''
        volume = (entry or {}).get('product', {}).get('volume_ml_primary')
        # A sales bundle total is never reused as a single product volume.
        if not OFFER.search(old_name):
            volume = volume or (entry or {}).get('product', {}).get('volume_ml')
        option = ' · '.join(v for v in (form, f'{volume:g}mL' if isinstance(volume, (int,float)) else '') if v)
        records[pid] = dict(name=name, name_status=name_status, brand=product['brand'],
            category=product['category'], option=option, active=(pid not in history and name is not None),
            origin='sheet' if sheet else 'legacy', product=product,
            original_names=[old_name], unresolved_label=product['brand'] + ' 제품 · 단품 확인 필요',
            name_evidence=deepcopy(projected) if projected else {'kind':'original_single_name' if name else 'unresolved_offer'},
            history={'original_entry':deepcopy(entry)} if entry else {'sheet_observation':deepcopy(sheet)},
            original_options=list(dict.fromkeys([option,*([old_display[pid]['option']] if pid in old_display else [])])),
            display_type=types.get(pid) or ({'크림제':'cream','로션제':'lotion'}.get(form)),
            schedule_role=deepcopy(schedule.get(pid)))
    for evidence in display.get('discovered_product_category_sources',[]):
        pid=evidence['product_id'];row=old_display[pid]
        if pid in records:raise ValueError('Discovered identity collision')
        records[pid]=dict(name=row['name'],name_status='single',brand=row['brand'],category=row['category'],
            option=row['option'],original_options=[row['option']],active=False,origin='discovered',original_names=[row['name']],
            unresolved_label=row['brand']+' 제품 · 단품 확인 필요',name_evidence=evidence,
            history={'display_observation':row},display_type=None,schedule_role=None,
            product=dict(id=pid,name=row['name'],brand=row['brand'],category=row['category'],roles=[],
                version=digest(evidence),kind='public_catalog_record',source={'url':None,'formulation_sha256':None},
                evidence_status='review_required',ingredient_disclosure=None,facts={},instructions=None))
    domestic=read(CONFIG/'domestic_ingredient_display.json') if include_display_sources else {'standaloneDisplayNames':{},'standaloneVersionLabels':{}}
    for pid,name in domestic['standaloneDisplayNames'].items():
        if pid not in records:
            label=domestic['standaloneVersionLabels'][pid]
            records[pid]=dict(name=name,name_status='single',brand='',category=None,option='',original_options=[''],
                active=False,origin='discovered',original_names=[name],unresolved_label='단품 확인 필요',
                name_evidence={'source':label['source']},history={'display_observation':{'name':name}},
                display_type=None,schedule_role=None,product=dict(id=pid,name=name,brand='',category=None,
                    version=digest(label),source={'url':None,'formulation_sha256':None},facts={},instructions=None))
        records[pid]['standalone_name']=name
    for pid,label in domestic['standaloneVersionLabels'].items():
        if pid not in records:raise ValueError('Unbound standalone label')
        records[pid]['standalone_label']=label
    result = dict(schema=SCHEMA, source_catalog_digest=digest(formula_catalog(source)),
                  original_catalog_hash=catalog_hash, source_metadata={k:v for k,v in source.items() if k!='products'},
                  source_order=[e['product']['product_id'] for e in source['products']],
                  inputs=inputs or {}, name_link_rejections=rejected_links,records=records,
                  external_labels=read(CONFIG/'product_discovery_labels.json') if include_display_sources else {})
    decode(json.dumps(result).encode())
    return result


def build(source_path=DEFAULT_SOURCE):
    if source_path is None:
        previous=read(RESOURCE)
        source={**previous['source_metadata'],'products':[previous['records'][pid]['history']['original_entry']
                                                        for pid in previous['source_order']]}
        if digest(formula_catalog(source))!=previous['source_catalog_digest']:
            raise ValueError('Original catalog provenance changed')
    elif source_path.suffix == '.zip':
        with ZipFile(source_path) as package:
            raw=package.read('public-engine-catalog.json')
            if sha256(raw).hexdigest()!=json.loads(package.read('skin_engine/config/app_public_package_review.json'))['catalog_sha256']:
                raise ValueError('Original source package catalog pin mismatch')
            source = json.loads(raw)
    else:
        source = read(source_path)
    paths = [ROOT/'build/catalog.json', CONFIG/'member_sheet_catalog.json', CONFIG/'member_sheet_catalog_history.json',
             CONFIG/'routine_display_product_types.json', CONFIG/'routine_schedule_role_labels.json']
    paths += [CONFIG/'routine_display_catalog.json',ROOT/'build/sheet_catalog_projection_report.json',CONFIG/'domestic_ingredient_display.json',CONFIG/'product_discovery_labels.json']
    compiled=read(paths[0]);compiled['legacy_offer_candidates_linked']=read(paths[-3])['legacy_offer_candidates_linked']
    from skin_engine.catalog_display_names import project_display_names
    checked=project_display_names(compiled['products'],read(paths[-3]))
    if checked!=compiled.get('single_product_display_names'):
        raise ValueError('Single product evidence requires a catalog rebuild')
    return compile_catalog(source, compiled, *[read(p) for p in paths[1:3]],
        inputs={str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest() for p in paths})


def sync(*,check=False,source=None):
    result=build(source)
    data=json.dumps(result,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n'
    if check:
        if RESOURCE.read_text()!=data:raise ValueError('Canonical catalog differs from source evidence')
    else:
        temporary=RESOURCE.with_suffix('.tmp');temporary.write_text(data);temporary.replace(RESOURCE)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=DEFAULT_SOURCE)
    parser.add_argument('--check', action='store_true')
    args=parser.parse_args()
    result=sync(check=args.check,source=args.source)
    print(json.dumps({'records':len(result['records']), 'active':sum(r['active'] for r in result['records'].values()),
        'unresolved_offers':sum(r['name'] is None for r in result['records'].values()),'bytes':RESOURCE.stat().st_size}))


if __name__ == '__main__':main()
