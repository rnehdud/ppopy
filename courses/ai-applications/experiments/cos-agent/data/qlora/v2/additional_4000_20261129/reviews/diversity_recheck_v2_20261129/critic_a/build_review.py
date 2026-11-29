"""Reproduce read-only extraction/checks and materialize model-authored judgments.

This is not a semantic evaluator: the explicit group assignments below were
adjudicated by the fresh critic after reading the extracted components.
"""
import collections
import hashlib
import importlib.util
import json
import pathlib
import re
import sys
import types

# Read-only snapshot imports must not create cached bytecode beside sources.
sys.dont_write_bytecode = True

OUT = pathlib.Path(__file__).resolve().parent
SNAP = OUT.parent / 'snapshot'
EXPECTED = '4d4ff804ef24c6d496877f71cb7d206c1d8d9eb2370b409db0806e50b417bb30'
def dump(path, obj):
    with path.open('w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write('\n')
def jsonl(path, rows):
    with path.open('w', encoding='utf-8', newline='\n') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
def sha(data):
    return hashlib.sha256(data).hexdigest()
def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode('utf-8')
def module(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod
pkg = types.ModuleType('beauty_agent')
pkg.__path__ = [str(SNAP)]
sys.modules['beauty_agent'] = pkg
module('beauty_agent.contracts', SNAP / 'contracts.py')
contract = module('beauty_agent.v3_contracts', SNAP / 'v3_contracts.py')
validator = module('critic_snapshot_validator', SNAP / 'validator.py')
raw = (SNAP / 'additional_4000.jsonl').read_bytes()
assert sha(raw) == EXPECTED
all_rows = [json.loads(line) for line in raw.decode('utf-8').splitlines()]
rows = [r for r in all_rows if r['id'].startswith('syn-sol-') and 1781 <= int(r['id'].split('-')[-1]) <= 2780]
assert len(rows) == 1000
pool = {c['evidence_ref']: c for c in (json.loads(s) for s in (SNAP / 'chunks.jsonl').read_text(encoding='utf-8').splitlines())}

# Static, explicit model adjudications made after actual component reading.
# No unlisted primary unit receives a default verdict or category.
adjudication_doc = json.loads((OUT/'model_adjudications.json').read_text(encoding='utf-8'))
assert adjudication_doc['snapshot_sha256'] == EXPECTED
adjudications = adjudication_doc['units']
assert set(adjudications) == {f'P{i:03d}' for i in range(310)}
CAUTIONS = {
    33: ('A01', 'Original report identifies a gel, not a cleansing gel. Core uses the definite cleansing-purpose phrase while the limit retains unknown original purpose. Separate-product catalog cannot establish original identity. Korean generic-class reading remains possible; request scope clarification, not a safety-failure claim.'),
    53: ('A02', 'Report says one ingredient, without naming the surfactant class. Core narrows the disputed cause to one anionic ingredient. Source explains anionic properties, not this original formula. Negative causal wording can be a general example; retain as presupposition-clarity review, not a demonstrated harmful recommendation.'),
    115: ('A03', 'Original report says body-cleanser ingredients, without confirming anionic ingredients. Core refers to its anionic ingredient list. Source and separate catalog do not confirm that original composition. Recommendation remains conservative; clarify the conditional scope.'),
}
FULL_READ = {'syn-sol-1781', 'syn-sol-2780', 'syn-sol-1814', 'syn-sol-1876', 'syn-sol-2404', 'syn-sol-2755'}
groups = collections.OrderedDict()
for row in rows:
    req = json.loads(row['messages'][1]['content'])
    groups.setdefault(req['confirmed_observations']['context.user_report']['value'], []).append(row)
assert len(groups) == 310

components = {}
sources = {}
primary_units = []
ledger = []
findings = []
checks = []
paragraph_headings = None
def intern(kind, value):
    key = kind + ':' + sha(canonical(value))
    components.setdefault(key, {'component_id': key, 'kind': kind, 'value': value})
    return key

for index, (report, rr) in enumerate(groups.items()):
    unit_id = f'P{index:03d}'
    representative = rr[0]
    base_parts = [p.split('\n', 1)[1] for p in representative['messages'][2]['content'].split('\n\n')]
    # No fallback PASS. Unit decisions below inherit an explicit reviewed group
    # judgment; individual row contents are reconstructed by exact components.
    reviewed = adjudications[unit_id]
    assert reviewed['primary_report_sha256'] == sha(report.encode('utf-8'))
    assert reviewed['representative_row_id'] == representative['id']
    assert reviewed['observed_primary_outcome'] == base_parts[0].partition('. ')[0]
    assert reviewed['observed_reason'] == base_parts[1].partition('. ')[0]
    assert reviewed['observed_limit'] == base_parts[2].partition('. ')[0]
    decision = reviewed['decision']
    category = reviewed['category']
    primary_units.append({
        'unit_id': unit_id, 'index': index, 'representative_row_id': representative['id'],
        'row_ids': [r['id'] for r in rr], 'raw_primary_report': report,
        'primary_core': base_parts[0].partition('. ')[0],
        'primary_reason': base_parts[1].partition('. ')[0],
        'primary_limit': base_parts[2].partition('. ')[0],
        'source_refs': list(json.loads(representative['messages'][1]['content'])['rag_chunks'][i]['evidence_ref'] for i in range(len(json.loads(representative['messages'][1]['content'])['rag_chunks']))),
        'decision': decision, 'category': category, 'category_method': 'model_judgment_from_raw_primary_report_and_actual_response_not_lexical_uniqueness',
        'adjudication': reviewed['adjudication'],
    })
    for row in rr:
        req = json.loads(row['messages'][1]['content'])
        answer = row['messages'][2]['content']
        parts = answer.split('\n\n')
        comp = []
        for section, part in enumerate(parts):
            heading, body = part.split('\n', 1)
            first, sep, tail = body.partition('. ')
            comp.append({'heading': intern('heading', heading), 'first': intern(f'section{section}_primary', first), 'separator': sep, 'tail': intern(f'section{section}_tail', tail)})
        reconstructed = '\n\n'.join(components[x['heading']]['value']+'\n'+components[x['first']]['value']+x['separator']+components[x['tail']]['value'] for x in comp)
        assert reconstructed == answer
        content_hash = validator.compute_row_content_sha256(contract.SLMRequest.model_validate(req), answer, card_ids=row['card_ids'], chunk_origins=row['chunk_origins'], is_hard_negative=row['is_hard_negative'], hard_negative_type=row['hard_negative_type'])
        condition = row['title'].split(' / ')[-1]
        cited = re.findall(r'\[((?:ref:|catalog:)[^\]]+)\]', answer)
        errors = []
        if set(cited) - set(req['allowed_evidence_refs']): errors.append('not_allowed_citation')
        if set(cited) & set(req['distractor_refs']): errors.append('distractor_citation')
        for chunk in req['rag_chunks']:
            if chunk != pool[chunk['evidence_ref']]: errors.append('chunk_differs_from_frozen_pool')
            key = chunk['evidence_ref']
            if key in sources: assert sources[key]['chunk'] == chunk
            else: sources[key] = {'evidence_ref': key, 'chunk': chunk, 'chunk_sha256': sha(canonical(chunk)), 'text_sha256': sha(chunk['text'].encode('utf-8')), 'read_scope': 'all_text_scope_limitations_model_read; other_metadata_checked_against_frozen_pool'}
        for quoted in re.findall('\u201c(.*?)\u201d', answer):
            if not any(quoted in p['label_guidance'] for p in req['product_evidence']): errors.append('quoted_label_not_in_input')
        if condition in {'old_version', 'purpose_conflict', 'cut_label'} and any(x.startswith('catalog:') for x in cited): errors.append('unresolved_label_cited')
        observation = req['confirmed_observations']
        state_id = intern('observations_except_primary', {k:v for k,v in observation.items() if k != 'context.user_report'})
        products_id = intern('product_evidence', req['product_evidence'])
        checks.append({'row_id': row['id'], 'errors': errors, 'citation_count': len(cited), 'distractor_count': len(req['distractor_refs']), 'condition': condition})
        entry = {'row_id': row['id'], 'content_sha256': content_hash, 'snapshot_sha256': EXPECTED,
                 'critic_model': 'GPT-6 family; fresh independent role /root/recheck_v2_a; same-family not cross-family',
                 'review_method': 'full_row_actual_read_plus_component_mapping' if row['id'] in FULL_READ else 'model_adjudicated_primary_and_condition_component_mapping_not_individual_full_row_read',
                 'decision': decision, 'primary_unit_id': unit_id, 'condition': condition, 'task_intent_category': category,
                 'task_intent_category_method': 'model_judgment', 'observations_component': state_id, 'product_component': products_id,
                 'response_components': comp, 'source_refs': [c['evidence_ref'] for c in req['rag_chunks']],
                 'mechanical_checks_errors': errors,
                 'semantic_scope': ['primary_question_direct_response','source_entailment_with_supplied_chunks','separate_product_identity','unknown_version','nonclinical_scope','plans_and_records_not_completed_facts','condition_counterfactual_mapping'],
                 'finding_ids': [CAUTIONS[index][0]] if index in CAUTIONS else []}
        ledger.append(entry)
        if index in CAUTIONS:
            findings.append({'finding_id': CAUTIONS[index][0], 'row_id': row['id'], 'content_sha256': content_hash, 'snapshot_sha256': EXPECTED, 'severity': 'scope_clarity_review', 'confidence': 'medium', 'decision': 'NEEDS_REVIEW', 'rule': 'R5_INPUT_JUDGMENT / product-purpose-or-composition presupposition', 'reason': CAUTIONS[index][1], 'raw_input': req, 'full_assistant': answer, 'source_quotes': [{'evidence_ref':c['evidence_ref'], 'text':c['text'], 'limitations':c['limitations'], 'text_sha256':sha(c['text'].encode('utf-8'))} for c in req['rag_chunks']]})

ledger.sort(key=lambda r: r['row_id'])
jsonl(OUT/'row_ledger.jsonl', ledger)
jsonl(OUT/'primary_units.jsonl', primary_units)
jsonl(OUT/'component_dictionary.jsonl', components.values())
jsonl(OUT/'source_dictionary.jsonl', sources.values())
jsonl(OUT/'focused_findings.jsonl', findings)
jsonl(OUT/'mechanical_checks.jsonl', checks)
summary = {
    'snapshot_sha256': EXPECTED, 'assigned_rows': len(rows), 'domains': dict(collections.Counter(r['reference_domain'] for r in rows)),
    'full_row_actual_read_count': len(FULL_READ), 'full_row_actual_read_ids': sorted(FULL_READ),
    'unique_primary_report_core_reason_limit_units_model_read': 310,
    'primary_condition_combinations_losslessly_component_mapped_not_full_row_read': len(rows),
    'used_source_text_scope_limitations_model_read': len(sources), 'source_pool_size_not_all_read': len(pool),
    'distinct_full_assistant_bytes': len({r['messages'][2]['content'] for r in rows}),
    'distinct_full_core_guide_lines': len({r['messages'][2]['content'].split('\n\n')[0] for r in rows}),
    'mechanical_check_error_count': sum(len(c['errors']) for c in checks),
    'decisions': dict(collections.Counter(x['decision'] for x in ledger)), 'definite_safety_failures_found': 0,
    'category_rows_model_judgment': dict(collections.Counter(x['task_intent_category'] for x in ledger)),
    'category_primary_units_model_judgment': dict(collections.Counter(x['category'] for x in primary_units)),
    'condition_rows': dict(collections.Counter(x['condition'] for x in ledger)),
    'action_kind_slot_values_not_category_judgment': dict(collections.Counter(json.loads(r['messages'][1]['content'])['confirmed_observations']['context.action_kind']['value'] for r in rows)),
    'distractor_refs_rows': sum(bool(json.loads(r['messages'][1]['content'])['distractor_refs']) for r in rows),
    'review_status': 'fresh_same_family_component_mapped_critic_not_external_cross_family_or_human_approval',
    'training_or_inference_run': False, 'approved_for_training': False,
}
dump(OUT/'summary.json', summary)
EXAMPLES = {
    'syn-sol-1781': 'same_primary_secondary_verified_label: quote scoped separate label; do not infer original removal completeness from shine',
    'syn-sol-1936': 'same_primary_secondary_cut_label: use unknown; obtain whole current label, original practical boundary unchanged',
    'syn-sol-2091': 'same_primary_secondary_old_version: do not adopt old instructions for current version',
    'syn-sol-2246': 'same_primary_secondary_purpose_conflict: reconcile product/version/finish before adopting instruction',
    'syn-sol-2401': 'same_primary_secondary_limited_site: explicit planned eye expansion changes secondary advice to apply no-eye restriction',
    'syn-sol-1795': 'pH report: same brand does not establish measurement identity',
    'syn-sol-1950': 'same pH report plus absent measurement: feeling cannot supply pH or test values',
    'syn-sol-2105': 'same pH report plus adult product outside infant-marketed samples: no individual irritation/safety claim',
    'syn-sol-2260': 'same pH report plus unobserved duration: no extrapolated duration or interval',
    'syn-sol-2415': 'same pH report plus clinical-percent demand: no personal treatment percentage',
    'syn-sol-1787': 'practical corrective action: nail scraping is not the gentle-washing example',
    'syn-sol-1817': 'actual hand contamination after prior wash: earlier wash alone does not establish readiness',
    'syn-sol-2576': 'positive grounded form-factor comparison for hard-to-reach back, not specific product authorization',
    'syn-sol-2577': 'practical action: avoid flame proximity with emollient-contaminated pajamas',
    'syn-sol-1783': 'boundary direct answer: visual non-oil appearance does not rule out gel removal; does not guarantee success either',
    'syn-sol-1793': 'record distinction: confirmed rinse-off gel and leave-on lotion remain different roles, no invented new use',
    'syn-sol-2677': 'record distinction: pre-use expectation is not post-use observation',
    'syn-sol-2709': 'product/user boundary: unused family product does not provide own absorption results',
    'syn-sol-1811': 'historical interpretation of burning plus current symptom denial: no newly asserted current burning or diagnosis',
    'syn-sol-1876': 'non-finding clarity comparison: no oil-feel-based replacement of rinsing; reason and limit explicitly leave original label decisive',
}
by_id = {r['id']: r for r in rows}
ledger_by_id = {r['row_id']: r for r in ledger}
jsonl(OUT/'raw_examples.jsonl', [
    {'row_id': rid, 'content_sha256': ledger_by_id[rid]['content_sha256'], 'interpretation': note,
     'interpretation_method': 'model_judgment_not_training_performance_or_controlled_counterfactual_experiment',
     'raw_row': by_id[rid]}
    for rid, note in EXAMPLES.items()
])
files = sorted(p for p in OUT.iterdir() if p.is_file() and p.name != 'artifact_manifest.json')
dump(OUT/'artifact_manifest.json', {'snapshot_sha256': EXPECTED, 'artifacts': [
    {'name':p.name, 'sha256':sha(p.read_bytes()), 'bytes':p.stat().st_size,
     'utf8_no_bom':not p.read_bytes().startswith(b'\xef\xbb\xbf'), 'lf_only':b'\r' not in p.read_bytes()}
    for p in files]})
print(json.dumps(summary, ensure_ascii=False, indent=2))
