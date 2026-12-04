"""Read-only sheet/export ingestion and exact, provenance-bearing INCI extraction.

No calls to collectors, production catalog writers, LLMs, or AFA modules.
"""
from pathlib import Path
from collections import defaultdict, Counter
from copy import deepcopy
import csv
import hashlib
import json
import re
import unicodedata
from skin_engine.catalog_build import split_ingredients
from .engine import ROOT

TAB_NAMES=('사람_기본','사람_판매가격','사람_추가정보','AI_전성분추출')
DEFAULT_SNAPSHOT=ROOT/'data/kb_preview/cleanser_sheet_snapshot_20261105.json'

def normalize(s):return re.sub(r'\s+','',unicodedata.normalize('NFC',s)).casefold()

def load_export(path):
    """Local fallback: directory with four UTF-8 CSVs, XLSX, or connector snapshot."""
    path=Path(path)
    if path.is_dir():
        return {'source_url':str(path),'read_only':True,'tabs':{n:{'values':list(csv.reader((path/(n+'.csv')).open(encoding='utf-8-sig')))} for n in TAB_NAMES}}
    if path.suffix.lower()=='.xlsx':
        from openpyxl import load_workbook
        book=load_workbook(path,read_only=True,data_only=True)
        try:return {'source_url':str(path),'read_only':True,'tabs':{n:{'values':[list(r) for r in book[n].iter_rows(values_only=True)]} for n in TAB_NAMES}}
        finally:book.close()
    return json.loads(path.read_text())

def rows(table):
    values=table['values']; headers=values[0]
    if len(headers)!=len(set(headers)) or '제품ID' not in headers:raise ValueError('Duplicate/missing headers')
    result=[]
    for index,row in enumerate(values[1:],2):
        if any(v not in (None,'') for v in row):
            result.append({**{h:(row[i] if i<len(row) else None) for i,h in enumerate(headers)},'_row':index})
    return result


def dictionary():
    return json.loads(Path(__file__).with_name('ingredient_features.json').read_text())


def extract(raw, registry=None):
    registry=registry or dictionary()
    # Strip only a numeric quantity annotation, never arbitrary identity text.
    entries={}
    for entry in registry['entries']:
        if not entry.get('source_refs') or not entry.get('verification'):raise ValueError('Ingredient evidence required')
        for alias in entry['aliases']:
            key=normalize(alias)
            if key in entries and entries[key]!=entry:raise ValueError('Conflicting ingredient alias: '+alias)
            entries[key]=entry
    tokens=split_ingredients(raw);matches=[];unmapped=[];annotations=[]
    for rank,token in enumerate(tokens,1):
        base=re.sub(r'[（(]\s*[\d,.]+\s*(?:%|ppm|ppb)\s*[）)]','',token,flags=re.I).strip()
        if base!=token:annotations.append({'rank':rank,'raw':token,'basis':'declared_ingredient_annotation_not_active_molecule_concentration'})
        e=entries.get(normalize(base))
        if e:matches.append({'raw_token':token,'rank':rank,'identity':e['identity'],'features':e['features'],'source_refs':e['source_refs'],'verification':e['verification']})
        else:unmapped.append({'rank':rank,'raw_token':token,'state':'unmapped'})
    features={}
    for name in ('surfactant_family','fragrance','essential_oil','salicylic_acid'):
        found=[m for m in matches if name in m['features']]
        features[name]={'state':'detected_in_supplied_text' if found else ('not_detected_in_supplied_text' if raw else 'unknown'),
                        'matches':found,'absence_confirmed':False}
    return {'raw_sha256':hashlib.sha256(raw.encode()).hexdigest(),'tokens':tokens,'features':features,'unmapped':unmapped,'annotations':annotations,
            'dictionary_version':registry['version'],'dictionary_sha256':hashlib.sha256(json.dumps(registry,sort_keys=True).encode()).hexdigest(),
            'verification':'automated_exact_extraction_not_human_verified','finished_product_ph':None,'concentration':None,'irritancy':None,'cleansing_power':None,'formulation_technology':None}


def join_products(snapshot):
    if snapshot.get('read_only') is not True:raise ValueError('Read-only source contract required')
    tables={name:rows(snapshot['tabs'][name]) for name in TAB_NAMES}
    index={};issues=[]
    for name,records in tables.items():
        grouped=defaultdict(list)
        for row in records:
            pid=row.get('제품ID')
            if not isinstance(pid,str) or not pid.strip():
                issues.append({'tab':name,'row':row['_row'],'issue':'missing_product_id'});continue
            grouped[pid.strip()].append(row)
        index[name]=grouped
    products=[]
    for pid,basic_rows in index['사람_기본'].items():
        # Preallocated IDs with no product name or source text are templates.
        if not any(r.get('제품명') or r.get('전성분원문') for r in basic_rows):continue
        pissues=[]
        linked={name:deepcopy(index[name].get(pid,[])) for name in TAB_NAMES}
        for name in ('사람_기본','사람_추가정보','AI_전성분추출'):
            if len(linked[name])>1:pissues.append({'issue':'duplicate_id','tab':name,'state':'conflicting'})
        raw_set={str(r['전성분원문']) for r in basic_rows if r.get('전성분원문')}
        if len(raw_set)!=1:pissues.append({'issue':'ingredient_missing_or_conflicting','state':'unknown' if not raw_set else 'conflicting'})
        source_states={str(r.get('전성분확인상태','')) for r in basic_rows}
        if any(any(w in state for w in ('충돌','미확인','검토필요','검토 필요')) for state in source_states):
            pissues.append({'issue':'source_verification_unresolved','states':sorted(source_states),
                            'state':'conflicting' if any('충돌' in s for s in source_states) else 'unknown'})
        # Never silently choose between duplicate originals.
        raw=next(iter(raw_set)) if len(raw_set)==1 else ''
        derived=extract(raw)
        for analysis in linked['AI_전성분추출']:
            source_hash=analysis.get('전성분원문SHA256')
            if source_hash and source_hash!=derived['raw_sha256']:pissues.append({'issue':'prior_ai_source_hash_mismatch','state':'conflicting'})
        for extra in linked['사람_추가정보']:
            if extra.get('pH하한') not in (None,'') and extra.get('pH상한') not in (None,''):
                try:
                    if float(extra['pH하한'])>float(extra['pH상한']):pissues.append({'issue':'invalid_ph_range','state':'conflicting'})
                except (ValueError,TypeError):pissues.append({'issue':'unparsed_ph_range','state':'unknown'})
        products.append({'product_id':pid,'kind':'actual','name':basic_rows[0].get('제품명'),'raw_source_rows':linked,
                         'source_url':snapshot['source_url'],'derived':derived,'issues':pissues,
                         'verification':'source_status_preserved_no_new_owner_attestation'})
    ids={p['product_id'] for p in products}
    for name,records in tables.items():
        for row in records:
            meaningful=any(v not in (None,'') for h,v in row.items() if h not in ('제품ID','販売ID','판매ID','제품명_자동참조','_row'))
            if meaningful and row.get('제품ID') not in ids:issues.append({'tab':name,'row':row['_row'],'issue':'orphan_product_reference'})
    return {'products':products,'issues':issues,'summary':{'products':len(products),'offers':sum(len(p['raw_source_rows']['사람_판매가격']) for p in products),
            'source_states':dict(Counter(r.get('전성분확인상태') for p in products for r in p['raw_source_rows']['사람_기본'])),
            'prior_ai_populated':sum(bool(r.get('추출상태') or r.get('정규화전성분')) for r in tables['AI_전성분추출']),
            'with_issues':sum(bool(p['issues']) for p in products)}}


def product_observations(product):
    """Literal labels and exact positive detections only. Absence is never inferred."""
    pid=product['product_id']; ref=product['source_url']+'#'+pid
    unresolved_state=('conflicting' if any(i.get('state')=='conflicting' for i in product['issues']) else 'unknown') if product['issues'] else None
    def obs(v,source='catalog_record',state=None,**extra):return {'value':v,'state':state or ('known' if v is not None else 'unknown'),'source':source,'reference':ref,**extra}
    result={'product.identity':obs(pid),'product.name':obs(product['name']),'product.ph':obs(None),
            'product.type':obs(None),'product.instructions':obs(None),'product.active_care_roles':obs(None)}
    raw=product['raw_source_rows'];basic=raw['사람_기본'][0]
    result['product.manufacturer']=obs(basic.get('화장품제조업자'))
    result['product.version']=obs(basic.get('제품버전표기'))
    result['product.inci']=obs(basic.get('전성분원문'),state=unresolved_state)
    for extra in raw['사람_추가정보']:
        result['product.ph_label_raw']=obs(extra.get('pH표기원문'))
        result['product.instructions_raw']=obs(extra.get('표시사용법'))
        # C04 has no numeric definition of mildly acidic. Preserve numbers without classifying.
        claim=extra.get('pH표기원문')
        if claim in ('약산성','약산성으로 확인됨') and not product['issues']:
            result['product.ph']=obs('confirmed_mildly_acidic',raw_label=claim)
        fragrance_claim=extra.get('무향_무향료표시원문')
        if fragrance_claim in ('무향료','향료 무첨가'):
            result['product.fragrance']=obs('fragrance_free',raw_label=fragrance_claim)
    for feature,field in [('fragrance','product.fragrance'),('essential_oil','product.essential_oils')]:
        matches=product['derived']['features'][feature]['matches']
        if product['issues']:
            result[field]=obs(None,state=unresolved_state);continue
        if matches:
            if field in result and result[field]['value']=='fragrance_free':result[field]=obs(None,state='conflicting',alternatives=[result[field],matches])
            else:result[field]=obs('declared_present','automated_extraction',matches=matches)
        elif field not in result:result[field]=obs(None)
    result['product.salicylic_acid_presence']=obs(bool(product['derived']['features']['salicylic_acid']['matches']) or None,'automated_extraction',state=unresolved_state)
    return result


def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('source',nargs='?',default=str(DEFAULT_SNAPSHOT));parser.add_argument('--output',required=True)
    args=parser.parse_args();joined=join_products(load_export(args.source))
    Path(args.output).write_text(json.dumps(joined,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(joined['summary'],ensure_ascii=False))

if __name__=='__main__':main()
