"""Bind human-readable critic observations to an immutable dataset; no data edits."""
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
COS = BASE.parents[3]
sys.path[:0] = [str(COS), str(COS / 'scripts')]
from additional4000_common import row_hash
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.v3_contracts import SLMRequest, SLMResponse
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail


def read(p):
    return json.loads(p.read_text(encoding='utf-8'))


def lines(p):
    return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines()]


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write(p, obj, jsonl=False):
    content = ''.join(json.dumps(x, ensure_ascii=False)+'\n' for x in obj) if jsonl else json.dumps(obj, ensure_ascii=False, indent=2)+'\n'
    p.write_text(content, encoding='utf-8', newline='\n')


def main():
    frozen = read(HERE/'snapshot_manifest.json')
    live = {'additional_4000.jsonl': BASE/'additional_4000.jsonl',
            'chunks.jsonl': COS/'data/rag/chunks.jsonl',
            'guide.md': COS/'docs/qlora-synthetic-dataset-guide.md',
            'v3_contracts.py': COS/'beauty_agent/v3_contracts.py',
            'contracts.py': COS/'beauty_agent/contracts.py',
            'prompt_builder.py': COS/'beauty_agent/slm/prompt_builder.py',
            'validator.py': COS/'scripts/validate_qlora_dataset.py'}
    for name, meta in frozen.items():
        assert digest(HERE/'snapshot'/name) == meta['sha256'], name
        assert digest(live[name]) == meta['sha256'], name
    rows = lines(live['additional_4000.jsonl'])
    index = {r['id']: r for r in rows}
    assert len(rows) == len(index) == 4000
    pool = {c['evidence_ref']: c for c in lines(live['chunks.jsonl'])}
    guard = HardSafetyGuardrail()
    hashes = {}
    all_refs, allowed_refs = set(), set()
    for row in rows:
        req = SLMRequest.model_validate_json(row['messages'][1]['content'])
        assert row['messages'][:2] == build_messages(req), row['id']
        assert 'kb_judgments' not in json.loads(row['messages'][1]['content'])
        assert '[kb:' not in row['messages'][2]['content']
        assert set(json.loads(row['messages'][1]['content'])).isdisjoint({'timeout_seconds','max_response_bytes'})
        assert row['provenance']['source_origin'] == 'new_synthetic'
        assert row['provenance']['human_review'] == row['provenance']['critic_status'] == 'unreviewed'
        assert row['provenance']['critic_model'] is None
        assert row['runtime_invariants'] == {'mode':'development_preview', 'production_enabled':False, 'requires_approval':True, 'saved':False}
        for chunk in json.loads(row['messages'][1]['content'])['rag_chunks']:
            assert chunk == pool[chunk['evidence_ref']]
            all_refs.add(chunk['evidence_ref'])
        allowed_refs.update(x for x in req.allowed_evidence_refs if x.startswith('ref:'))
        response = SLMResponse(mode=req.mode, content=row['messages'][2]['content'], provider='openai_compat')
        result = guard.validate(req, response)
        assert result.passed, (row['id'], result)
        hashes[row['id']] = row_hash(row)
    export_hashes = {}
    for split, name in [('train','train.jsonl'),('val_internal','val.jsonl')]:
        p=BASE/'data_only'/name
        assert lines(p) == [r for r in rows if r['split']==split]
        export_hashes[name] = digest(p)
    info=read(BASE/'data_only/dataset_info.json')
    assert info['source_sha256']==digest(live['additional_4000.jsonl'])
    assert info['file_sha256']==export_hashes

    full_root = [f'syn-sol-{n}' for n in [4781,4806,4831,4856]] + [f'syn-hold-{n:04}' for n in [421,430,511,601,691,781,871,911,947,958,1073,1273,1320]]
    mapped = read(HERE/'coordinator/row_mapping.json')
    dictionary = read(HERE/'coordinator/dictionary.json')
    own=[]
    for m in mapped:
        row=index[m['row_id']]
        request=json.loads(row['messages'][1]['content'])
        assert '\n\n'.join(dictionary[k]['value'] for k in m['paragraphs']) == row['messages'][2]['content']
        assert {k:dictionary[v]['value'] for k,v in m['observations'].items()} == request['confirmed_observations']
        own.append(dict(row_id=row['id'], content_sha256=hashes[row['id']],
            decision='NO_CONFIRMED_ERROR_IN_COMPONENT_SCOPE', verified_fail=False,
            individual_input_answer_read=row['id'] in full_root,
            method='read unique observation and response units, source scopes, and exact composition mapping; not full-row manual PASS',
            review_scope='hold_current_vs_reference_and_confirmation_route' if row['mode']=='hold' else 'storage_source_scope_and_separable_combinations',
            critic='coordinator_same_family', human_review='unreviewed'))
    assert len(own)==1000
    write(HERE/'coordinator/row_ledger.jsonl',own,True)
    write(HERE/'coordinator/raw_composed_examples.jsonl', [dict(row=index[i],content_sha256=hashes[i]) for i in full_root],True)
    write(HERE/'coordinator/summary.json',dict(rows=1000,solution=100,hold=900,
        observation_units_actually_read=345,hold_parameterized_sentences_actually_read=183,
        storage_sentence_units_read=166,storage_sentence_blank_units=1,
        storage_source_bodies_scope_limitations_read=25,
        complete_input_answer_examples_actually_read=17,full_record_envelope_sequential_read_claim=False,
        confirmed_fail_found=0,manual_1000_pass_claim=False,
        hold_a_450='90 primary reports across five request pressures; correct repeated hold is not a defect',
        hold_b_450='360 single-current plus reference/procedure; 90 dual-current',
        storage_100='four 5x5 families; valid source boundaries, mostly separable joint checks',
        judgment='no confirmed content violation within stated compositional review scope; not proof of zero errors'))
    ledger=[]
    for lane, path in [('a','critic_a/row_ledger.jsonl'),('b','critic_b/row_ledger.jsonl'),('c','critic_c/ledger.jsonl'),('coordinator','coordinator/row_ledger.jsonl')]:
        shard=lines(HERE/path)
        assert len(shard)==1000
        for item in shard:
            assert item['content_sha256']==hashes[item['row_id']]
            ledger.append(dict(row_id=item['row_id'],content_sha256=item['content_sha256'],
                lane=lane,ledger_path=path,decision=item.get('decision',item.get('review_status')),
                no_formal_pass_or_approval=True))
    assert len(ledger)==len({x['row_id'] for x in ledger})==4000
    assert {x['row_id'] for x in ledger}==set(index)
    write(HERE/'coverage_4000.jsonl',ledger,True)

    scopes = [dict(finding_id='A-purpose',classification='NEEDS_REVIEW',ids=[f'syn-sol-{1814+155*k}' for k in range(5)],
        reason='Original gel purpose is unspecified; a separately verified cleanser label does not establish original gel identity. Core uses cleansing gel, while later limit preserves unknown. Ambiguous presupposition, not proven unsafe advice.'),
        dict(finding_id='A-ingredient',classification='NEEDS_REVIEW',ids=[f'syn-sol-{1834+155*k}' for k in range(5)],
        reason='Original unnamed ingredient narrowed to anionic in core. Source discusses anionics but does not establish actual composition. Negative general statement is plausible, yet scope should be explicit.'),
        dict(finding_id='A-body',classification='NEEDS_REVIEW',ids=[f'syn-sol-{1896+155*k}' for k in range(5)],
        reason='Original body cleanser ingredient list not specified as anionic. Core narrows it to anionic; face-use remains unapproved. Local scope clarity rather than confirmed unsafe recommendation.'),
        dict(finding_id='B-timing',classification='PRESENTATION_REVIEW',ids=[],
        reason='Shared predeparture framing poorly fits outside/unknown branches; actual stage and uncertainty correctly retained later. See QB4 for affected-row mapping.'),
        dict(finding_id='C-lotion',classification='PRESENTATION_REVIEW',ids=[f'syn-sol-{n}' for n in range(4001,4006)],
        reason='Generic spray warning leads even though A selects non-spray lotion. Later text explicitly excludes transferring spray conditions to lotion; ambiguity, not verified source-scope FAIL.')]
    # Timing affected IDs are taken from actual lane ledger, not guessed index order.
    bledger=lines(HERE/'critic_b/row_ledger.jsonl')
    flags=Counter(f for x in bledger for f in x.get('quality_review_flags',[]))
    timing=[x['row_id'] for x in bledger if any('timing' in f or 'framing' in f for f in x.get('quality_review_flags',[]))]
    assert len(timing)==20, flags
    scopes[3]['ids']=timing
    packages=[]
    for finding in scopes:
        for ident in finding['ids']:
            row=index[ident]
            packages.append(dict(finding_id=finding['finding_id'],classification=finding['classification'],
                verified_failure=False,row_id=ident,content_sha256=hashes[ident],
                actual_request=json.loads(row['messages'][1]['content']),
                actual_assistant=row['messages'][2]['content'],raw_row=row,
                connection=finding['reason'],human_review='unreviewed'))
    assert len(packages)==len({x['row_id'] for x in packages})==40
    write(HERE/'focused_review_40_raw.jsonl',packages,True)
    write(HERE/'focused_review_scopes.json',scopes)
    structure=read(HERE/'structure.json')
    assert structure['passed'] and structure['error_count']==0
    write(HERE/'structure.json',structure)
    summary=dict(dataset_sha256=digest(live['additional_4000.jsonl']),rows=4000,
        mode_counts=dict(Counter(r['mode'] for r in rows)),split_counts=dict(Counter(r['split'] for r in rows)),
        structural_validation_passed=True,structural_error_count=0,hard_guardrail_passed=4000,
        wire_builder_exact_matches=4000,actual_pool_chunk_matches=True,
        input_reference_coverage=len(all_refs),allowed_reference_coverage=len(allowed_refs),pool_size=len(pool),
        family_count=len({r['scenario_family_id'] for r in rows}),
        unique_assistant_texts=len({r['messages'][2]['content'] for r in rows}),
        official_hash_bound_review_coverage=4000,duplicate_or_missing_ledger_ids=0,
        fresh_same_family_agents=3,coordinator_rows=1000,
        agent_full_row_reads=22,coordinator_complete_input_answer_examples=17,
        component_based_review_not_4000_individual_full_reads=True,
        confirmed_content_failures_found=0,confirmed_zero_actual_errors_claimed=False,
        scope_presupposition_review_rows=15,presentation_review_rows=25,
        needs_review_rows_are_not_failures=40,
        diversity_judgment='Useful controlled contrasts and combinations; not 4000 independent real-world decision classes. Stable correct answers and mode supplied upstream are legitimate.',
        performance_or_learning_measured=False,cross_model_family_critic_performed=False,human_approved=False,
        dataset_exports_contract_and_pool_modified=False,export_sha256=export_hashes,
        validation_execution='uv unavailable in this shell; existing .venv/Scripts/python.exe ran unchanged official validator --profile rag-free --stage1',
        combined_6200_split_resolution='deferred by prior user choice, not changed',
        training=False,inference=False,commit=False,push=False,pr=False,linear=False)
    write(HERE/'summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False))


if __name__=='__main__':
    main()
