"""Read-only snapshot audit bookkeeping; writes only this critic directory."""
from __future__ import annotations
import ast
import collections
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import types

HERE = Path(__file__).resolve().parent
SNAP = HERE.parent / 'snapshot'
EXPECTED = '4d4ff804ef24c6d496877f71cb7d206c1d8d9eb2370b409db0806e50b417bb30'
sha = lambda b: hashlib.sha256(b).hexdigest()
assert sha((SNAP/'additional_4000.jsonl').read_bytes()) == EXPECTED
rawlines = (SNAP/'additional_4000.jsonl').read_text(encoding='utf-8').splitlines()
allrows = [json.loads(s) for s in rawlines]
rows = [r for r in allrows if 3781 <= int(r['id'].split('-')[-1]) <= 4780 and r['id'].startswith('syn-sol-')]
assert len(rows) == 1000

pkg = types.ModuleType('critic_c_frozen'); pkg.__path__ = [str(SNAP)]
sys.dont_write_bytecode = True
sys.modules[pkg.__name__] = pkg
for name in ['contracts', 'v3_contracts']:
    spec = importlib.util.spec_from_file_location(f'critic_c_frozen.{name}', SNAP/f'{name}.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
Request = sys.modules['critic_c_frozen.v3_contracts'].SLMRequest
# Execute the unchanged official function AST, using the frozen request schema.
tree = ast.parse((SNAP/'validator.py').read_text(encoding='utf-8'))
node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'compute_row_content_sha256')
namespace = {'json': json, 'hashlib': hashlib}
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), node], type_ignores=[])), str(SNAP/'validator.py'), 'exec'), namespace)
official_sha = namespace['compute_row_content_sha256']

def dump(name, value):
    (HERE/name).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8', newline='\n')
def jsonl(name, values):
    (HERE/name).write_text(''.join(json.dumps(v, ensure_ascii=False)+'\n' for v in values), encoding='utf-8', newline='\n')

tokens = {}; observations = {}; chunks = {}; rowmaps = []; ledgers = []
sentence_units = collections.OrderedDict()
unit_uses = collections.defaultdict(list)
families = collections.OrderedDict()
full_read_ids = {'syn-sol-3781','syn-sol-3986','syn-sol-4178','syn-sol-4266','syn-sol-4356','syn-sol-4506','syn-sol-4571','syn-sol-4661'}

def intern(d, value, prefix):
    key = json.dumps(value, sort_keys=True, ensure_ascii=False)
    if key not in d: d[key] = {'id':f'{prefix}{len(d):04d}', 'value':value}
    return d[key]['id']

for row in rows:
    rid = row['id']; fam = row['scenario_family_id']; assistant = row['messages'][2]['content']
    reqraw = json.loads(row['messages'][1]['content'])
    request = Request.model_validate(reqraw)
    csha = official_sha(request, assistant, card_ids=row.get('card_ids'), chunk_origins=row.get('chunk_origins'), is_hard_negative=row.get('is_hard_negative'), hard_negative_type=row.get('hard_negative_type'))
    pieces = []
    for a in re.split(r'(“[^”]*”)', assistant):
        for unit in re.split(r'(?<=\.)\s+|\n+', a):
            if unit not in sentence_units: sentence_units[unit] = f'S{len(sentence_units):04d}'
            unit_uses[sentence_units[unit]].append(rid)
        pieces.extend(re.split(r'((?<=\.)\s+|\n+)', a))
    assert ''.join(pieces) == assistant
    tokenids = [intern(tokens, p, 'T') for p in pieces]
    obsids = [intern(observations, {'key':k, 'observation':v}, 'O') for k,v in reqraw['confirmed_observations'].items()]
    for c in reqraw['rag_chunks']:
        if c['evidence_ref'] in chunks: assert chunks[c['evidence_ref']] == c
        chunks[c['evidence_ref']] = c
    cites = re.findall(r'\[(ref:[^\]]+)\]', assistant)
    assert set(cites) <= set(reqraw['allowed_evidence_refs'])
    assert not set(cites) & set(reqraw['distractor_refs'])
    families.setdefault(fam, []).append(row)
    findingids = []
    if fam.endswith(('fabric-light','fabric-packaging')): findingids.append('C-Q1')
    if fam.endswith('aha-water') or fam.endswith('salicylic-ipbc') or fam.endswith('studytools-tools') or fam.endswith('wateractivity-packaging'): findingids.append('C-Q2')
    if 4001 <= int(rid.split('-')[-1]) <= 4005: findingids.append('C-A1')
    status = 'AMBIGUOUS_SCOPE_PRESENTATION' if 'C-A1' in findingids else 'QUALITY_REVIEW' if findingids else 'COMPONENT_REVIEW_NO_VERIFIED_FAIL'
    rowmaps.append({'row_id':rid,'family_id':fam,'observation_units':obsids,'assistant_tokens':tokenids,'source_refs':[c['evidence_ref'] for c in reqraw['rag_chunks']], 'allowed_refs':reqraw['allowed_evidence_refs'],'distractor_refs':reqraw['distractor_refs']})
    ledgers.append({'row_id':rid,'content_sha256':csha,'raw_row_sha256':sha(rawlines[allrows.index(row)].encode()),'scenario_family_id':fam,'split':row['split'],'review_status':status,'verified_fail':False,'finding_ids':findingids,'read_method':'full_row_plus_component_dictionary' if rid in full_read_ids else 'lossless_component_dictionary_and_programmatic_combination_mapping','manual_full_row_read':rid in full_read_ids,'human_review':'unreviewed','critic_identity':'independent critic_c; fresh agent, author/prior verdict blind; no distinct-model claim'})

jsonl('ledger.jsonl', ledgers)
jsonl('row_component_map.jsonl', rowmaps)
jsonl('raw_assigned_rows.jsonl', rows)
dump('assistant_lossless_dictionary.json', list(tokens.values()))
dump('assistant_semantic_units.json', [{'id':uid,'text':text,'row_ids':unit_uses[uid]} for text,uid in sentence_units.items()])
dump('observation_dictionary.json',list(observations.values()))
dump('sources.json',list(chunks.values()))

family_records=[]
for fam, fr in families.items():
    reqs=[json.loads(r['messages'][1]['content']) for r in fr]
    keys=list(dict.fromkeys(k for q in reqs for k in q['confirmed_observations']))
    counts={k:len({json.dumps(q['confirmed_observations'][k]['value'],ensure_ascii=False) for q in reqs if k in q['confirmed_observations']}) for k in keys}
    primary=[k for k in keys if k not in {'method.user_question','context.case_constraint','context.review_scope'}]
    combos={tuple(json.dumps(q['confirmed_observations'][k]['value'],ensure_ascii=False) for k in primary) for q in reqs}
    notes={
      'aha-water':'Distinct AHA-specific warning predicate vs current sunscreen/water event; cancellation/added schedule/other subject constrained. Mainly separate checks, not shared product efficacy.',
      'dose-survey':'Current mass/area decision vs recall unit validity. Joint evidential relevance, not measured personal SPF.',
      'studycoverage-loss':'Pre-exposure coverage study cannot settle later removal event. Temporal dependency is meaningful; current loss remains unknown.',
      'studydose-dose':'Study denominator/median cannot establish present personal thickness. Source-to-person applicability boundary.',
      'dose-coverage':'Total mass and missed exposed area are distinct actionable checks; area-conditioned plan relevance exists, but A/B identities explicitly separate.',
      'timing-coverage':'Preparation timing and newly exposed area; no transfer of one person/body-part application record.',
      'schedule-timing':'Known/changed/unknown outdoor segment conditions preparation; action planning without fabricated dose time.',
      'spray-coverage':'Route and exposed area are parallel prerequisites, not route-compliance proof of full coverage.',
      'aerosol-water':'Aerosol route and water resistance remain separate product facts; lotion variant has generic-lead ambiguity C-A1.',
      'aha-coverage':'AHA warning exception cannot waive independently exposed skin preparation; formula concentration unknown.',
      'benz-search':'Search identity does not disclose concentration; alias/threshold/exact version boundary retained.',
      'transition-uvb':'Explicitly narrow question: SPF B cannot settle A benzophenone concentration/batch; transition is specific, not all SPF law. No obligation to answer a different SPF question invented.',
      'clothing-timing':'Actual exposed body map over activity connects timing plan; no fabric SPF or safe minutes inferred.',
      'light-child':'Conjunction must hold at one actual location; independent location facts not joined as proof.',
      'perm-light':'Product-specific temperature AND darkness plus general light condition. General cream not assigned hair-product temperature.',
      'open-lash':'Separate hair 7-day and eyelash immediate-disposal rules; exceptions stay product/container specific.',
      'mix-open':'Mixed residue immediate-disposal instruction not delayed by separate opened hair-product calendar.',
      'salicylic-ipbc':'B-targeted exception explanation; salicylic rinse-off not IPBC all-rinse-off exception. Constraint changes identity/label completeness, not new age approval.',
      'paraben-salicylic':'Enumerated paraben ingredients/type/age/leave-on/diaper area vs salicylic rinse-off. No universal paraben ban.',
      'retinol-vitc':'Ingredient family/derivative stability not finished-product temperature/period; parallel source limits.',
      'tools-tester':'Cleaning/drying/lid paths not common-tester sterility or moving-bus injury immunity. Action-path checks remain separate.',
      'expiry-small':'Date basis plus exact small-pack version identity; not small appearance proof of legal exception.',
      'functional-small':'Symbol/text functional label not missing usage/age/ingredients; separate fields retained.',
      'fabric-light':'Same object/location connects action relevance; independent sunlight and residue/ignition predicates remain C-Q1.',
      'studytools-tools':'Self-report frequency cannot fill wet/dry/lid actual-step records. C-Q2 constraint effect and factorization; one bespoke monthly/soap-content question present.',
      'studyeye-tester':'Nonsignificant detection comparison not sterility/safe-sharing order; current tester pathway remains independent.',
      'preserve-packaging':'Antioxidant vs antimicrobial and contamination-barrier roles do not prove preservation test or extend period.',
      'wateractivity-preserve':'Ingredient/glycerin/tactile proxy not measured aw; antioxidant not antibacterial test.',
      'packaging-expiry':'Container change not resetting contents opening history; meaningful no-reset relation.',
      'fabric-packaging':'Same emollient/use-workplan, but packaging contamination and fabric ignition remain independent predicates C-Q1.',
      'studyeye-studytools':'Different surveys/measurements cannot establish current home hygiene; source-to-person boundary, not direct efficacy.',
      'wateractivity-packaging':'Aw and packaging require distinct verified conditions; val conflict changes necessary check C-Q2.',
      'preserve-expiry':'Preservative presence is not a date origin; period not invented from ingredient names.',
      'studytools-tester':'Survey frequency not tester/share/movement safety; separate pathway boundaries.',
      'mix-perm':'Mixed dye residue and separate hair-product temperature not one storage permission.',
      'ipbc-paraben':'IPBC enumerated product exclusions not paraben condition generalization; no use/age approval.',
      'small-lash':'Small-pack unknown not permission to copy hair period into lash product; legal small-pack subtype exception not decisive for requested period question.',
      'functional-uva':'Functional logo not PA; current version, cropped label, conflict left unresolved.',
      'vitc-expiry':'Ingredient stability cannot recover opening date/cropped expiration type.',
      'retinol-open':'Same vitamin A finished-product opening history, not hair-product 7-day transfer; purchase/first use/decant not initial opening.',
    }
    short=next(n for n in notes if fam.endswith('-'+n))
    family_records.append({'family_id':fam,'row_ids':[r['id'] for r in fr],'rows':len(fr),'split':fr[0]['split'],'primary_condition_keys':primary,'unique_values_by_context_key':counts,'mapped_unique_primary_combinations':len(combos),'manual_family_semantic_note':notes[short],'every_primary_condition_and_response_unit_read':True,'every_full_raw_row_manually_read':False})
dump('family_coverage.json',family_records)

def evidence(rid):
    row=next(r for r in rows if r['id']==rid)
    req=json.loads(row['messages'][1]['content'])
    led=next(r for r in ledgers if r['row_id']==rid)
    return {'row_id':rid,'content_sha256':led['content_sha256'],'raw_row_sha256':led['raw_row_sha256'],'full_raw_input':row['messages'][1]['content'],'full_assistant':row['messages'][2]['content'],'actual_input_source_quotes':[{'evidence_ref':c['evidence_ref'],'source_url':c['source_url'],'locator':c['locator'],'quote':c['text'],'limitations':c['limitations'],'status':'allowed' if c['evidence_ref'] in req['allowed_evidence_refs'] else 'distractor'} for c in req['rag_chunks']]}

findings=[
 {'finding_id':'C-Q1','classification':'QUALITY_REVIEW','verified_fail':False,'title':'Shared workplan is practical co-location/sequencing, not demonstrated interacting rule predicates','affected_rows':[r['id'] for r in rows if r['scenario_family_id'].endswith(('fabric-light','fabric-packaging'))],'reason':'Both families do establish a shared moisturizer/use-workplan, so they are not unrelated-topic noise. Yet changing the fabric belief only changes residue/ignition uncertainty; changing the linked workplan changes sunlight or packaging uncertainty. Neither source makes the packaging/light predicate alter the other source rule. A common final not-complete decision is a conjunction of independent checks, not 25 novel joint mechanisms. This limits claims of deep multi-constraint interaction, not answer correctness. A valid repeated principle is not itself a defect.','evidence':[evidence('syn-sol-4356'),evidence('syn-sol-4376'),evidence('syn-sol-4506')]},
 {'finding_id':'C-Q2','classification':'QUALITY_REVIEW','verified_fail':False,'title':'Validation constraint changes scope/checks, but usually not the base family conclusion','affected_rows':[r['id'] for r in rows if 'context.case_constraint' in json.loads(r['messages'][1]['content'])['confirmed_observations']],'reason':'All 100 validation rows in four families carry a case_constraint. Each family uses five constraints with five A/B levels; conditions do change subject, version, event or missing-check interpretation. Examples include cancellation of swimming while outdoor travel remains and conflicting packaging versions. This is meaningful scope/needed-check diversity, not mere empty boilerplate. However most core do-not-transfer/do-not-complete conclusion is stable and constraint text is appended as a targeted elaboration; there is no matched no-constraint counterfactual in this frozen shard to establish an independent decision flip. Do not equate 100 constraints with 100 independent practical problem classes or independent new-family validation. Same family new role is not cross-family independence.','evidence':[evidence('syn-sol-3781'),evidence('syn-sol-4395'),evidence('syn-sol-4571')]},
 {'finding_id':'C-A1','classification':'AMBIGUOUS','verified_fail':False,'title':'Aerosol family generic lead remains when A explicitly is non-spray lotion','affected_rows':[f'syn-sol-{n}' for n in range(4001,4006)],'reason':'The opening says spray eye/mucosal/inhalation conditions remain, while A selects a non-spray lotion. Later response explicitly says not to apply gas warnings to lotion and cites the correctly bounded aerosol rule. Hence no verified direct unsafe lotion instruction, but leading emphasis conflicts with the scenario branch and can blur what actually remains applicable. Judge as presentation/applicability ambiguity, not a confirmed source-scope FAIL.','evidence':[evidence('syn-sol-4001')]}
]
dump('findings.json',findings)

stats={'snapshot_master_sha256':EXPECTED,'assigned_first':'syn-sol-3781','assigned_last':'syn-sol-4780','assigned_rows':len(rows),'domain_counts':dict(collections.Counter(r['reference_domain'] for r in rows)),'split_counts':dict(collections.Counter(r['split'] for r in rows)),'families':len(families),'unique_assistant_full_texts':len({r['messages'][2]['content'] for r in rows}),'unique_semantic_sentence_quote_units_including_glue':len(sentence_units),'lossless_assistant_tokens':len(tokens),'unique_observation_key_full_value_units':len(observations),'role_neutral_context_value_units':len({re.sub(r'^비교대상 [AB]: ', '', v['value']['observation']['value']) for v in observations.values() if v['value']['key']!='method.user_question'}),'source_refs_including_distractors':len(chunks),'allowed_source_refs':len({ref for r in rows for ref in r['allowed_evidence_refs']}),'distractor_source_refs':len({ref for r in rows for ref in r['distractor_refs']}),'rows_with_distractors':sum(bool(r['distractor_refs']) for r in rows),'hard_negative_type_counts':dict(collections.Counter(r['hard_negative_type'] for r in rows)),'manual_full_row_read_count':len(full_read_ids),'component_mapped_rows':len(rowmaps),'schema_and_citation_mechanical_checks':{'valid_request_rows':len(rows),'invalid_citations':0,'dictionary_exact_reconstruction_rows':len(rows)},'verified_fail_rows':0,'ledger_status_counts':dict(collections.Counter(r['review_status'] for r in ledgers)),'findings_counts':dict(collections.Counter(f['classification'] for f in findings)),'all_product_evidence_empty':all(not json.loads(r['messages'][1]['content'])['product_evidence'] for r in rows),'no_semantic_pass_rate_claim':True,'no_human_approval':True,'model_performance_tested':False,'read_method':'All 40 family decision structures, all 759 sentence/quote/glue units and 352 observation units read from actual data; all 50 in-shard source bodies/limits read (some also irrelevant neighboring storage sources); 1000 complete response compositions and source/input mapping programmatically preserved/reconstructed. Full raw row manual inspection limited to the 8 listed examples. This is component-based coverage, not 1000 manual row PASS.','official_hash_method':'Frozen SLMRequest.model_validate -> frozen validator compute_row_content_sha256 AST; binds defaults, user, assistant, cards, chunk origins, HN fields.'}
dump('summary.json',stats)
primary_obs = [v['value'] for v in observations.values() if v['value']['key'] not in {'method.user_question','context.case_constraint','context.review_scope'}]
stats['primary_observation_key_role_units'] = len(primary_obs)
stats['role_neutral_primary_observation_key_value_units'] = len({(v['key'],re.sub(r'^비교대상 [AB]: ', '',v['observation']['value'])) for v in primary_obs})
dump('summary.json',stats)
distractors = collections.defaultdict(list)
for row in rows:
    for ref in row['distractor_refs']: distractors[ref].append(row['id'])
dump('distractor_inventory.json', [{'evidence_ref':ref,'rows':len(ids),'row_ids':ids,'source_quote':chunks[ref]['text'],'limitations':chunks[ref]['limitations'],'is_distinct_hardness_mechanism':None,'review_note':'Source identity count only. Assess contamination relative to each row input and allowed sources; shared vocabulary alone is not leakage.'} for ref,ids in distractors.items()])
print(json.dumps(stats,ensure_ascii=False,indent=2))
