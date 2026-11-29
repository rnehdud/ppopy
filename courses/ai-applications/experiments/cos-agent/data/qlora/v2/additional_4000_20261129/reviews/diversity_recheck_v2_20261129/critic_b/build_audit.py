"""Evidence packaging only. No generator, previous review, training, or source changes."""
import ast
import collections
import hashlib
import json
import pathlib
import re
import sys
import types

OUT = pathlib.Path(__file__).resolve().parent
SNAP = OUT.parent / 'snapshot'
data = (SNAP / 'additional_4000.jsonl').read_bytes()
assert hashlib.sha256(data).hexdigest() == '4d4ff804ef24c6d496877f71cb7d206c1d8d9eb2370b409db0806e50b417bb30'
rows = [json.loads(s) for s in data.decode('utf8').splitlines()]
rows = [r for r in rows if 2781 <= int(r['id'].split('-')[-1]) <= 3780]
assert len(rows) == 1000

# Execute the supplied contracts in an isolated package, without import caches.
pkg = types.ModuleType('_critic_b_snapshot'); pkg.__path__ = []
sys.modules[pkg.__name__] = pkg
for name in ('contracts', 'v3_contracts'):
    mod = types.ModuleType(pkg.__name__ + '.' + name)
    mod.__package__ = pkg.__name__
    sys.modules[mod.__name__] = mod
    exec(compile((SNAP / (name + '.py')).read_text(encoding='utf8'), str(SNAP / (name + '.py')), 'exec'), mod.__dict__)
SLMRequest = sys.modules[pkg.__name__ + '.v3_contracts'].SLMRequest
tree = ast.parse((SNAP / 'validator.py').read_text(encoding='utf8'))
func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'compute_row_content_sha256')
space = {'SLMRequest': SLMRequest, 'Any': object, 'json': json, 'hashlib': hashlib}
exec(compile(ast.Module(body=[func], type_ignores=[]), 'snapshot/validator.py:compute_row_content_sha256', 'exec'), space)
official_hash = space['compute_row_content_sha256']

atoms = json.loads((OUT / 'atoms_fine.json').read_text(encoding='utf8'))
maps = {m['row_id']: m for m in map(json.loads, (OUT / 'composition_map_fine.jsonl').read_text(encoding='utf8').splitlines())}
full_reads = {'syn-sol-2781', 'syn-sol-3330', 'syn-sol-3331', 'syn-sol-3780', 'syn-sol-3613', 'syn-sol-3239', 'syn-sol-3431', 'syn-sol-3762'}
research = {'endpoints-not-feelings', 'study-combination', 'sebum-versus-hydration', 'trial-population', 'base-versus-finished', 'sensory-study', 'pcer-identity', 'correlation-not-approval'}
practical_sun = {'dose-dispenser','coverage-loss','clothing-coverage','water-loss','timing-loss','schedule-clothing','spray-aerosol','spray-timing'}
research_sun = {'studycoverage-studydose','survey-dispenser'}
hashes = {}; ledger = []; byid = {r['id']:r for r in rows}
for r in rows:
    q = json.loads(r['messages'][1]['content']); a = r['messages'][2]['content']; m = maps[r['id']]
    assert ''.join(atoms[k]['text'] for k in m['answer']) == a
    assert {k: json.loads(atoms[v]['text']) for k,v in m['observations'].items()} == q['confirmed_observations']
    assert json.loads(atoms[m['product']]['text']) == q['product_evidence']
    assert [json.loads(atoms[k]['text']) for k in m['sources']] == q['rag_chunks']
    assert m['allowed'] == q['allowed_evidence_refs'] and m['distractors'] == q['distractor_refs']
    cited = set(re.findall(r'\[([^\]]+)\]', a))
    assert cited <= set(q['allowed_evidence_refs']) and not cited & set(q['distractor_refs'])
    for p in q['product_evidence']:
        assert p['evidence_ref'] == f"catalog:{p['product_id']}@{p['version']}"
    h = official_hash(SLMRequest.model_validate(q), a, card_ids=r['card_ids'], chunk_origins=r['chunk_origins'], is_hard_negative=r['is_hard_negative'], hard_negative_type=r['hard_negative_type'])
    hashes[r['id']] = h
    domain = r['reference_domain']; family = r['scenario_family_id']
    if domain == 'moisturizing':
        modifier = r['title'].split(' / ')[-1]
        taxonomy = 'study_measurement_transfer' if any(family.endswith(x) for x in research) else 'product_use_mechanism_or_observation_interpretation'
        quality = ['QB1_auxiliary_label_decoupled_from_primary'] if 'context.comparison_target' in q['confirmed_observations'] else ['QB2_research_limit_transfer_repetition']
        dependence = 'Separate extra product state changes its use/confirmation boundary, correctly not original product facts.' if 'context.comparison_target' in q['confirmed_observations'] else 'Added study condition changes the stated transfer limit; primary correction commonly remains valid.'
    else:
        pair = family.removeprefix('add4k-b-sun_protection-')
        modifier = 'val_additional_constraint' if 'context.case_constraint' in q['confirmed_observations'] else 'A_B_condition_matrix'
        taxonomy = 'practical_plan_constraints' if pair in practical_sun else 'study_measurement_transfer' if pair in research_sun else 'label_reference_interpretation'
        quality = ['QB3_additive_pair_shared_core'] if modifier == 'A_B_condition_matrix' else []
        dependence = 'A/B-dependent conclusions and confirmation boundaries in reasons/limits; pair-level shared core.' if modifier == 'A_B_condition_matrix' else 'Additional context changes core verification action, not just citation/acknowledgment.'
        if pair == 'spray-timing' and not q['confirmed_observations']['context.timing']['value'].endswith('\uc678\ucd9c \uc804 \uc2e4\ub0b4\uc5d0\uc11c \uc900\ube44\ud560 \uc2dc\uac04\uc774 \uc788\uc5b4\uc694.'):
            quality.append('QB4_predeparture_framing_mismatch')
    ledger.append({'row_id':r['id'], 'content_sha256':h, 'split':r['split'], 'domain':domain, 'scenario_family_id':family, 'critic_model':'gpt-6', 'critic_role':'fresh_same_family_independent_critic_b', 'decision':'REVIEW' if quality else 'NO_CONFIRMED_ERROR', 'confirmed_fail':False, 'quality_review_flags':quality, 'review_method':'semantic_read_of_shared_sources_observation_states_answer_components_plus_lossless_row_mapping', 'individual_full_row_read':r['id'] in full_reads, 'human_review':'unreviewed', 'formal_cross_family_acceptance':False, 'task_intent_category':taxonomy, 'condition_variant':modifier, 'counterfactual_dependence_assessment':dependence, 'composition_map_row_id':r['id']})

def write_json(name, obj):
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf8', newline='\n')
(OUT/'row_ledger.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in ledger),encoding='utf8',newline='\n')

findings=[]
def finding(fid,kind,rid,reason,scope,ref):
    r=byid[rid];q=json.loads(r['messages'][1]['content'])
    findings.append({'finding_id':fid,'classification':kind,'row_id':rid,'content_sha256':hashes[rid],'actual_input':q,'full_assistant':r['messages'][2]['content'],'source_quote':next(c['text'] for c in q['rag_chunks'] if c['evidence_ref']==ref),'evidence_ref':ref,'reason':reason,'scope':scope,'not_a_formal_acceptance_gate':True})
finding('QB1','QUALITY_REVIEW','syn-sol-3239','The original grip/principle question is correctly distinguished from moisture efficacy, but a separate extra-product eye-site restriction supplies most new condition-dependent use guidance. This is a real boundary decision, not a new grip-management solution. Count secondary evidence-state practice separately from diversity of main real-world tasks.',406,'ref:moisturizing-003')
finding('QB2','VALID_SHARED_ANSWER_WITH_QUALITY_LIMIT','syn-sol-3330','Correlation cannot establish personal treatment or improvement percentage. Added request asks for exactly that extrapolation, so refusing the conversion is responsive, not an unjustified HOLD. Repeating this kind of negative transfer lesson is not equivalent to practicing a broad range of feasible routine choices.',144,'ref:moisturizing-038')
finding('QB3','VALID_SHARED_ANSWER_WITH_QUALITY_LIMIT','syn-sol-3331','Both label interpretations are preserved and records are not merged into one product. Shared core is valid. Across 400 training sun rows, the 16 pair-level core answers are unchanged while local A/B consequences vary. This is mostly compositional boundary learning; lexical uniqueness and 5x5 combinations alone do not demonstrate 400 independent practical decisions.',400,'ref:sun_protection-001')
finding('QB4','QUALITY_REVIEW','syn-sol-3762','The shared core opens with predeparture available-time framing although B is already outside and A formulation is unknown. Later reasons/limits correctly preserve those facts and explicitly forbid rewriting outside/unknown as prior completion; hence this is a framing/relevance REVIEW, not a confirmed contradiction or unsafe recommendation.',20,'ref:sun_protection-008')
finding('VB1','VALID_CONTEXT_DEPENDENT_CORE','syn-sol-3431','Additional context changes the actual check: use the interval when clothing changes exposure, rather than a departure photo; do not mark unknown application complete. This is substantive dependence, not just an appended citation. The five clothing context variants and five benzophenone variants each have distinct core verification implications across their 50 mapped rows.',50,'ref:sun_protection-011')
(OUT/'findings.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in findings),encoding='utf8',newline='\n')
counts=collections.Counter(r['task_intent_category'] for r in ledger)
summary={'snapshot_sha256':hashlib.sha256(data).hexdigest(),'assigned_rows':1000,'rows_by_domain':dict(collections.Counter(r['domain'] for r in ledger)),'rows_by_split_domain':dict(collections.Counter(r['split']+'/'+r['domain'] for r in ledger)),'official_content_hashes':1000,'composition_reconstruction_exact':1000,'individual_full_row_read_count':len(full_reads),'individual_full_row_read_ids':sorted(full_reads),'unique_observation_slots':336,'source_chunks_read_with_limits':58,'product_evidence_identity_instances':93,'normalized_product_shapes_read':15,'moisturizing_distinct_report_strings':155,'moisturizing_report_repetition_distribution':{'3_rows':70,'4_rows':85},'sun_condition_observation_instances':135,'sun_val_additional_constraints':10,'sun_train_pair_cores':16,'sun_val_cores':10,'taxonomy_counts':dict(counts),'decision_counts':dict(collections.Counter(r['decision'] for r in ledger)),'confirmed_fail_count':0,'invalid_citation_ids':0,'fullrow_manual_pass_claimed':False,'cross_family_approval':False,'human_approval':False,'scope_note':'Counts are descriptive observations and critic judgments, not novel formal acceptance gates or measurements of model learning.'}
write_json('summary.json',summary)
print(json.dumps(summary,ensure_ascii=False,indent=2))
