"""Offline AI-first development data processing. No network, writes to sources or production.

AI source reviews live in a versioned registry; runtime extraction/validation is
deterministic and is never called another AI review or a human attestation.
"""
from collections import Counter,defaultdict
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import random
import re
from .products import normalize,extract,join_products,load_export,DEFAULT_SNAPSHOT,product_observations

HERE=Path(__file__).parent
POLICY='AI-first-development-only-20261105'
FEATURES=('surfactant_family','fragrance','essential_oil','salicylic_acid')
CHARGES={'anionic','nonionic','amphoteric_zwitterionic','cationic','conditional','unknown'}

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def registry():return json.loads((HERE/'ingredient_features_v3.json').read_text())

def validate_registry(reg):
    if reg.get('production_enabled') is not False or reg.get('policy')!=POLICY:raise ValueError('Development registry only')
    aliases={};ids=set()
    for e in reg['entries']:
        if e['identity'] in ids:raise ValueError('Duplicate identity')
        ids.add(e['identity'])
        content={k:v for k,v in e.items() if k!='record_sha256'}
        if e.get('record_sha256')!=digest(content):raise ValueError('Reviewed entry changed without new review')
        if not e.get('evidence_ids') or not e.get('review',{}).get('actor'):raise ValueError('Missing review evidence')
        for key in e['evidence_ids']:
            s=reg['sources'][key]
            if not s.get('url') or not s.get('locator') or not s.get('reviewed_fact'):raise ValueError('Missing source scope')
            if s['reviewed_fact_sha256']!=hashlib.sha256(s['reviewed_fact'].encode()).hexdigest():raise ValueError('Source review drift')
        t=e.get('taxonomy')
        if t and (t['charge_class'] not in CHARGES or t['chemical_family'] in CHARGES or not t['subfamily'] or not t['conditions']):
            raise ValueError('Charge and chemical family must be separate')
        for a in e['aliases']:
            n=normalize(a)
            if n in aliases and aliases[n]['identity']!=e['identity']:raise ValueError('Ambiguous alias')
            aliases[n]=e
    return aliases

def identity_part(token):
    return re.sub(r'[（(]\s*[\d,.]+\s*(?:%|ppm|ppb)\s*[）)]','',token,flags=re.I).strip()

def validate_extraction(raw,result,reg):
    """Recheck exact original spans and mappings independently from extractor output.

    Unknown segments remain unknown; punctuation loss and joined tokens are flagged.
    This is a second programmatic check, not independent AI/human review.
    """
    aliases=validate_registry(reg); errors=[];spans=[];cursor=0;unresolved_segments=[]
    if result['raw_sha256']!=hashlib.sha256(raw.encode()).hexdigest():errors.append('raw_hash_mismatch')
    for rank,token in enumerate(result['tokens'],1):
        start=raw.find(token,cursor)
        if start<0:errors.append('token_not_exact_original_span');continue
        gap=raw[cursor:start]
        if gap.strip(' ,，;；\n\r\t'):errors.append('unaccounted_original_text')
        spans.append({'rank':rank,'start':start,'end':start+len(token),'raw_token':token})
        cursor=start+len(token)
        # Never recover concatenated names by guessing missing separators.
        if len(token.split())>6 and normalize(identity_part(token)) not in aliases:
            unresolved_segments.append({'rank':rank,'reason':'possible_missing_delimiters_or_annotation','raw_token':token})
    if raw[cursor:].strip(' ,，;；\n\r\t'):errors.append('unaccounted_original_tail')
    matched={}
    for f in result['features'].values():
        for m in f['matches']:matched[m['rank']]=m
    for rank,token in enumerate(result['tokens'],1):
        expected=aliases.get(normalize(identity_part(token)))
        observed=matched.get(rank)
        if expected and expected.get('features') and (not observed or observed['identity']!=expected['identity'] or observed['features']!=expected['features']):errors.append('mapping_disagrees_with_reviewed_entry')
        if observed and not expected:errors.append('unsupported_mapping')
    return {'passed':not errors,'errors':sorted(set(errors)),'original_spans':spans,'unresolved_segments':unresolved_segments,
            'method':'independent_original_span_and_registry_check','actor':'automated_validator',
            'human_reviewed':False,'ai_cross_review_performed':False}

def compare_sources(left,right,reg,identity):
    """Classify differences; formula/version uncertainty never becomes a union."""
    aliases=validate_registry(reg)
    a=extract(left,reg);b=extract(right,reg)
    def canon(tokens):return [aliases.get(normalize(identity_part(t)),{}).get('identity',normalize(identity_part(t))) for t in tokens]
    ca,cb=canon(a['tokens']),canon(b['tokens'])
    quantities=lambda ts:[re.findall(r'[（(]\s*[\d,.]+\s*(?:%|ppm|ppb)\s*[）)]',t,re.I) for t in ts]
    differences=[]
    if not left or not right:differences.append('original_missing')
    elif ca==cb:
        if quantities(a['tokens'])!=quantities(b['tokens']):differences.append('quantity_annotation')
        elif left==right:differences.append('identical')
        elif [normalize(t) for t in a['tokens']]==[normalize(t) for t in b['tokens']]:differences.append('formatting')
        else:differences.append('verified_alias_or_formatting')
    elif Counter(ca)==Counter(cb):differences.append('order')
    else:differences.append('ingredient_identity_or_missing_token')
    qa=defaultdict(list);qb=defaultdict(list)
    for identity_name,annotation in zip(ca,quantities(a['tokens'])):qa[identity_name].append(annotation)
    for identity_name,annotation in zip(cb,quantities(b['tokens'])):qb[identity_name].append(annotation)
    quantity_diffs=[{'identity':name,'left':qa[name],'right':qb[name]} for name in sorted(set(qa)&set(qb)) if sorted(qa[name])!=sorted(qb[name])]
    if quantity_diffs and 'quantity_annotation' not in differences:differences.append('quantity_annotation')
    same=all(identity.get(k) is True for k in ('product','option','market','formula_version'))
    simple=set(differences)<={'identical','formatting','verified_alias_or_formatting'}
    versioned=(all(identity.get(k) is True for k in ('product','option','market'))
               and identity.get('confirmed_distinct_versions') is True and bool(identity.get('version_evidence')))
    return {'left_sha256':a['raw_sha256'],'right_sha256':b['raw_sha256'],'identity_check':identity,
            'difference_types':differences,'left_only':list((Counter(ca)-Counter(cb)).elements()),
            'right_only':list((Counter(cb)-Counter(ca)).elements()),
            'quantity_differences':quantity_diffs,
            'position_differences':[{'rank':i+1,'left':ca[i] if i<len(ca) else None,'right':cb[i] if i<len(cb) else None}
                for i in range(max(len(ca),len(cb))) if (ca[i] if i<len(ca) else None)!=(cb[i] if i<len(cb) else None)],
            'resolution':'separate_confirmed_versions' if versioned else ('equivalent' if same and simple else 'additional_evidence_needed'),
            'merged_formula':None,'versions_preserved':True}

def dependencies(product,reg):
    aliases=validate_registry(reg)
    raw=product['raw_source_rows']['사람_기본'][0].get('전성분원문') or ''
    tokens=extract(raw,reg)['tokens']
    # Every token is indexed, including unmapped: adding a new alias invalidates it.
    used=[aliases[normalize(identity_part(t))] for t in tokens if normalize(identity_part(t)) in aliases]
    source_ids={key for e in used for key in e['evidence_ids']}
    return {'source_rows_sha256':digest(product['raw_source_rows']),'policy':POLICY,
            'token_entry_hashes':{normalize(identity_part(t)):aliases.get(normalize(identity_part(t)),{}).get('record_sha256') for t in tokens},
            'source_reviews_sha256':digest({key:reg['sources'][key] for key in sorted(source_ids)})}

def needs_reprocess(previous,product,reg):return previous!=dependencies(product,reg)

def reprocess(previous_products,source_products,reg,reviews):
    """Actually reprocess changed dependencies; keep unaffected review artifacts intact."""
    old={p['product_id']:p for p in previous_products};out=[];changed=[];reused=[]
    for p in source_products:
        deps=dependencies(p,reg)
        deps['source_resolution_sha256']=digest(reviews.get(p['product_id']))
        previous=old.get(p['product_id'])
        if previous and previous['processing_dependencies']==deps:
            out.append(deepcopy(previous));reused.append(p['product_id'])
        else:out.append(process_product(p,reg,reviews));changed.append(p['product_id'])
    return {'products':out,'changed':changed,'reused':reused,'removed_ids':sorted(set(old)-{p['product_id'] for p in source_products})}

def conflict_reviews():return json.loads((HERE/'source_reconciliation_v3.json').read_text())

def process_product(product,reg,reviews):
    p=deepcopy(product);basic=p['raw_source_rows']['사람_기본'][0]
    raw=basic.get('전성분원문') or ''
    derived=extract(raw,reg);v=validate_extraction(raw,derived,reg)
    review=reviews.get(p['product_id']);scope=[]
    if any(i['issue']=='source_verification_unresolved' for i in p['issues']):
        if review and review['source_rows_sha256']==digest(p['raw_source_rows']):scope=review['restricted_fields']
        else:scope=['inci'];review={'status':'additional_evidence_needed','reason':'No current source-bound resolution'}
    if not raw or not basic.get('제품_전성분근거URL') or not basic.get('자료확인일') or not v['passed']:scope=list(set(scope+['inci']))
    # Structural restrictions are field scoped. Old AI output is never consumed.
    for issue in p['issues']:
        if issue['issue']=='ingredient_missing_or_conflicting':scope+=['inci']
        if issue['issue'] in ('invalid_ph_range','unparsed_ph_range'):scope+=['ph']
        if issue['issue']=='duplicate_id':
            if issue['tab']=='사람_기본':scope+=['inci','manufacturer']
            elif issue['tab']=='사람_추가정보':scope+=['ph','instructions','fragrance_label']
    scope=sorted(set(scope))
    aliases=validate_registry(reg);surfactants=[]
    for m in derived['features']['surfactant_family']['matches']:
        entry=aliases[normalize(identity_part(m['raw_token']))]
        surfactants.append(dict(m,taxonomy=entry['taxonomy'],original_span=next((s for s in v['original_spans'] if s['rank']==m['rank']),None),
                               dictionary_entry_hash=entry['record_sha256'],review=entry['review']))
    feature_state={}
    for name in FEATURES:
        matches=derived['features'][name]['matches']
        feature_state[name]={'status':'restricted_source_evidence' if 'inci' in scope else ('eligible_positive_observation' if matches else 'not_detected_not_absence'),
                             'matched_count':len(matches),'absence_confirmed':False,'human_approval_required':False}
    soaps=any(m['taxonomy']['subfamily']=='soap' for m in surfactants)
    nonsoaps=any(m['taxonomy']['subfamily']!='soap' for m in surfactants)
    derived.update(validation=v,surfactants=surfactants,feature_eligibility=feature_state,
      charge_classes=sorted({m['taxonomy']['charge_class'] for m in surfactants}),
      chemical_families=sorted({m['taxonomy']['chemical_family'] for m in surfactants}),
      mapped_subset_composition='soap_and_nonsoap_detected' if soaps and nonsoaps else ('soap_detected' if soaps else 'nonsoap_detected' if nonsoaps else 'unknown'),
      whole_formula_classification='unknown',
      mapping_coverage={'tokens':len(derived['tokens']),'mapped':len(derived['tokens'])-len(derived['unmapped']),'unmapped':len(derived['unmapped'])},
      review_history=[{'actor':'automated_pipeline','method':'exact_token_mapping','dictionary_version':reg['version'],'policy':POLICY,
                      'ai_review_performed_in_this_stage':False,'human_reviewed':False}],
      eligibility='restricted_ingredient_evidence' if 'inci' in scope else ('partial_development_use' if any(derived['features'][f]['matches'] for f in FEATURES) else 'no_mapped_feature'),
      restricted_fields=scope,source_reconciliation=review,production_enabled=False)
    p['derived']=derived
    # Reuse existing adapter on a derived view only. Restrict each field separately.
    view=deepcopy(p);view['issues']=[]
    obs=product_observations(view)
    if 'inci' in scope:
        for f in ('product.inci','product.fragrance','product.essential_oils','product.salicylic_acid_presence'):
            obs[f].update(value=None,state='unknown',restriction='source_evidence_unresolved')
    if 'manufacturer' in scope:obs['product.manufacturer'].update(value=None,state='unknown')
    if 'ph' in scope:obs['product.ph'].update(value=None,state='unknown')
    if 'instructions' in scope:obs['product.instructions'].update(value=None,state='unknown')
    if 'fragrance_label' in scope:obs['product.fragrance'].update(value=None,state='unknown')
    for feature,field in [('fragrance','product.fragrance'),('essential_oil','product.essential_oils')]:
        if obs[field]['state']=='conflicting':
            derived['feature_eligibility'][feature]['status']='restricted_conflicting_claim'
    for observation in obs.values():
        if observation['source']=='automated_extraction':
            observation['derivation']={'raw_sha256':derived['raw_sha256'],'dictionary_version':reg['version'],
                 'dictionary_sha256':derived['dictionary_sha256'],'policy':POLICY,'validator_passed':v['passed'],
                 'method':'exact_mapping_not_new_AI_review','human_reviewed':False}
    # pH/labels are independently supplied claims, never inferred from the family.
    p['preview_observations']=obs
    p['processing_dependencies']=dependencies(p,reg)
    p['processing_dependencies']['source_resolution_sha256']=digest(reviews.get(p['product_id']))
    return p

def audit_samples(products,seed=20261105):
    rng=random.Random(seed);groups=defaultdict(list)
    for p in products:
        for f,s in p['derived']['feature_eligibility'].items():groups[f+':'+s['status']].append(p['product_id'])
        for charge in p['derived']['charge_classes']:groups['charge:'+charge].append(p['product_id'])
    selected={k:rng.sample(sorted(set(v)),min(3,len(set(v)))) for k,v in sorted(groups.items())}
    return {'seed':seed,'stratified':selected,'random_all':rng.sample(sorted(p['product_id'] for p in products),min(12,len(products))),
            'human_review_status':'prepared_not_reviewed','precision':None,'recall':None,'false_positive_rate':None,'false_negative_rate':None,
            'reason':'No independently adjudicated ground truth; functional tests and coverage are not accuracy',
            'review_fields':['raw span','identity/version','false positive','false negative','taxonomy','evidence'],'source_lookup':'products.json by product_id'}

def run(snapshot=None,reg=None,reviews=None):
    snapshot=load_export(DEFAULT_SNAPSHOT) if snapshot is None else snapshot
    reg=registry() if reg is None else reg;validate_registry(reg)
    reviews=conflict_reviews() if reviews is None else reviews
    joined=join_products(snapshot);products=[process_product(p,reg,reviews) for p in joined['products']]
    unmapped=defaultdict(lambda:{'occurrences':0,'product_ids':set(),'raw_variants':set()})
    for p in products:
        for t in p['derived']['unmapped']:
            row=unmapped[normalize(identity_part(t['raw_token']))];row['occurrences']+=1;row['product_ids'].add(p['product_id']);row['raw_variants'].add(t['raw_token'])
    unmapped_rows=[dict(normalized_token=k,occurrences=v['occurrences'],product_ids=sorted(v['product_ids']),raw_variants=sorted(v['raw_variants'])) for k,v in unmapped.items()]
    unmapped_rows.sort(key=lambda r:(-r['occurrences'],r['normalized_token']))
    allowed=sum(p['derived']['eligibility']=='partial_development_use' for p in products)
    features={f:dict(Counter(p['derived']['feature_eligibility'][f]['status'] for p in products)) for f in FEATURES}
    summary={**joined['summary'],'dictionary_entries':len(reg['entries']),'dictionary_version':reg['version'],
       'partial_development_use':allowed,'restricted_ingredient_evidence':sum(p['derived']['eligibility']=='restricted_ingredient_evidence' for p in products),
       'no_mapped_feature':sum(p['derived']['eligibility']=='no_mapped_feature' for p in products),
       'partial_use_rate':allowed/len(products) if products else 0,'rate_denominator':'all source products; not full-ingredient verification or accuracy',
       'full_formula_verified':0,'unmapped_unique_normalized':len(unmapped_rows),'unmapped_occurrences':sum(v['occurrences'] for v in unmapped_rows),
       'products_with_unmapped':sum(bool(p['derived']['unmapped']) for p in products),'feature_eligibility':features,
       'total_tokens':sum(len(p['derived']['tokens']) for p in products),'production_enabled':False,'human_reviews_performed':0,'independent_ai_cross_reviews_performed':0}
    return {'summary':summary,'products':products,'unmapped':unmapped_rows,'audit_samples':audit_samples(products),'join_issues':joined['issues']}

def main():
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--output-dir',required=True);a=p.parse_args();dest=Path(a.output_dir);dest.mkdir(parents=True,exist_ok=True)
    result=run()
    for name,value in result.items():(dest/(name+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result['summary'],ensure_ascii=False))

if __name__=='__main__':main()
