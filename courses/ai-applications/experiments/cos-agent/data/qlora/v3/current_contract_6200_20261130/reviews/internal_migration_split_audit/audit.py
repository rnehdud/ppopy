"""Independent read-only reconciliation; no approval or content scoring."""
import collections
import hashlib
import importlib.util
import json
import pathlib
import subprocess
import sys
sys.dont_write_bytecode = True

OUT = pathlib.Path(__file__).resolve().parent
PKG = OUT.parents[1]
COS = PKG.parents[3]
ROOT = COS.parents[3]
sys.path.insert(0, str(COS))
from beauty_agent.v3_contracts import SLMRequest
spec = importlib.util.spec_from_file_location('audit_current_validator', COS/'scripts/validate_qlora_dataset.py')
validator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = validator
spec.loader.exec_module(validator)
def sha(raw): return hashlib.sha256(raw).hexdigest()
def canonical(obj): return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode('utf-8')
def load(path): return [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines() if x.strip()]
def dump(name, obj):
    with (OUT/name).open('w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2); f.write('\n')
def jsonl(name, objects):
    with (OUT/name).open('w', encoding='utf-8', newline='\n') as f:
        for obj in objects: f.write(json.dumps(obj, ensure_ascii=False)+'\n')
def payload(row):
    req = SLMRequest.model_validate(json.loads(row['messages'][1]['content']))
    return {'user':req.model_dump(mode='json'), 'assistant':row['messages'][2]['content'],
            'card_ids':sorted(row.get('card_ids') or []), 'chunk_origins':row.get('chunk_origins') or {},
            'is_hard_negative':row.get('is_hard_negative'), 'hard_negative_type':row.get('hard_negative_type')}
def hashes(row):
    p = payload(row)
    current = validator.compute_row_content_sha256(SLMRequest.model_validate(json.loads(row['messages'][1]['content'])), p['assistant'],card_ids=p['card_ids'],chunk_origins=p['chunk_origins'],is_hard_negative=p['is_hard_negative'],hard_negative_type=p['hard_negative_type'])
    assert current == sha(canonical(p))
    legacy = json.loads(json.dumps(p))
    assert legacy['user']['reference_question'] is None
    legacy['user'].pop('reference_question')
    return current, sha(canonical(legacy)), p

paths = {
    'original900':COS/'data/qlora/v2/qlora_solution_hold_v2.jsonl',
    'additional900':COS/'data/qlora/v2/additional_900_20261126/qlora_solution_hold_additional_900.jsonl',
    'solution400':PKG/'archive/source_400_before.jsonl',
    'additional4000':COS/'data/qlora/v2/additional_4000_20261129/additional_4000.jsonl',
    'dataset':PKG/'qlora_solution_hold_6200.jsonl', 'split_plan':PKG/'split_plan.json',
    'build_receipt':PKG/'build_receipt.json', 'split_changes':PKG/'changes/split_75_before_after.jsonl',
    'historical_migration':PKG/'reviews/historical_pass_hash_migrated.jsonl',
    'pending_index':PKG/'reviews/pending_4401_index.jsonl',
    'original900_review':COS/'data/qlora/v2/reviews/stage1_critic.jsonl',
    'additional900_review':COS/'data/qlora/v2/additional_900_20261126/reviews/additional_900_critic.jsonl',
    'current_validator':COS/'scripts/validate_qlora_dataset.py',
    'current_contract':COS/'beauty_agent/v3_contracts.py',
    'train_export':PKG/'data_only/train.jsonl', 'val_export':PKG/'data_only/val.jsonl',
}
input_manifest = {k:{'path':str(p.relative_to(ROOT)).replace('\\','/'),'sha256':sha(p.read_bytes()),'bytes':p.stat().st_size} for k,p in paths.items()}
receipt = json.loads(paths['build_receipt'].read_text(encoding='utf-8'))
plan = json.loads(paths['split_plan'].read_text(encoding='utf-8'))
issues = []
def check(condition, message, raw=None):
    if not condition: issues.append({'message':message,'raw_evidence':raw})

original = {}
origin = {}
source_rows = {}
for label in ('original900','additional900','solution400','additional4000'):
    rr = load(paths[label]); source_rows[label] = rr
    check(input_manifest[label]['sha256']==receipt['source_sha256'][label], 'source SHA mismatch',label)
    for r in rr:
        check(r['id'] not in original,'duplicate original row id',r['id'])
        original[r['id']] = r; origin[r['id']] = label
current_rows = load(paths['dataset']); current = {r['id']:r for r in current_rows}
check(len(current)==len(current_rows)==6200,'current ID count not 6200')
check(set(current)==set(original),'original/current ID set differs')
check(input_manifest['dataset']['sha256']==receipt['current_dataset_sha256'],'dataset SHA differs from receipt')
check(input_manifest['split_plan']['sha256']==receipt['split_plan_sha256'],'plan SHA differs from receipt')
reviews = {}
for label in ('original900_review','additional900_review'):
    for r in load(paths[label]):
        check(r['row_id'] not in reviews,'duplicate historical review ID',r['row_id'])
        reviews[r['row_id']] = r
hist_rows = load(paths['historical_migration']); hist = {r['row_id']:r for r in hist_rows}
pending_rows = load(paths['pending_index']); pending = {r['row_id']:r for r in pending_rows}
split_rows = load(paths['split_changes']); split_log = {r['row_id']:r for r in split_rows}
check(len(hist)==len(hist_rows)==1799,'migration IDs/count mismatch')
check(len(pending)==len(pending_rows)==4401,'pending IDs/count mismatch')
check(not set(hist)&set(pending) and set(hist)|set(pending)==set(current),'review/pending partition differs from dataset')
check(set(hist)==set(reviews)-{'syn-sol-0742'},'migration does not equal historical reviews minus 0742')
check(len(split_log)==len(split_rows)==75,'split change index IDs/count mismatch')
row_proofs=[]; migration_proofs=[]; moved=[]; changed_old=[]
semantic_changes=[]; answer_changes=[]; wire_only=[]; approval_changes=[]; renamed=[]
input_hashes=collections.defaultdict(list)
for rid, new in current.items():
    old = original[rid]
    nh,nl,np = hashes(new); oh,ol,op = hashes(old)
    same_payload = np==op
    same_raw_input = new['messages'][1]['content']==old['messages'][1]['content']
    same_input = json.loads(new['messages'][1]['content'])==json.loads(old['messages'][1]['content'])
    same_answer = new['messages'][2]['content']==old['messages'][2]['content']
    if not same_answer: answer_changes.append(rid)
    if not same_input: semantic_changes.append(rid)
    if same_input and not same_raw_input: wire_only.append(rid)
    input_hashes[sha(canonical(np['user']))].append(rid)
    if new['split']!=old['split']:
        moved.append(rid)
        check(old['split']=='train' and new['split']=='val_internal','forbidden split direction',rid)
        check(rid in split_log,'actual split change absent from log',rid)
        if rid in split_log:
            log=split_log[rid]
            check(log['from_split']==old['split'] and log['to_split']==new['split'],'split before/after differs',rid)
            check(log['family']==new['scenario_family_id'] and log['group_id']==new['group_id'],'split log identity differs',rid)
            check(log['old_content_sha256']==oh and log['new_content_sha256']==nh,'split log content hashes differ',rid)
    if origin[rid] in {'original900','additional900'}:
        check(new['split']==old['split'],'old1800 split changed',rid)
        if new != old: changed_old.append(rid)
    check(not(old['split']=='val_internal' and new['split']=='train'),'validation moved to training',rid)
    if (new['scenario_family_id'],new['group_id'])!=(old['scenario_family_id'],old['group_id']): renamed.append(rid)
    if new['provenance']!=old['provenance']: approval_changes.append(rid)
    if rid in hist:
        hr=hist[rid]; lr=reviews[rid]
        check(same_payload,'changed reviewed payload migrated',rid)
        check(same_input and same_answer and new['messages'][0]==old['messages'][0],'historical migrated system/semantic input/answer altered',rid)
        check(hr['content_sha256']==nh,'migrated current hash mismatch',rid)
        check(hr['legacy_content_sha256']==ol==nl==lr['content_sha256'],'legacy hash proof failed',rid)
        check(lr['decision']=='PASS','non-PASS historical review promoted',rid)
        check(all(hr.get(k)==v for k,v in lr.items() if k!='content_sha256'),'historical review field altered',rid)
        check(hr.get('new_critic_review') is False and hr.get('decision_origin')=='historical_unchanged_review_schema_hash_migration','migration mislabels new review',rid)
        check(new['provenance']==old['provenance'],'approval/provenance altered during migration',rid)
        migration_proofs.append({'row_id':rid,'source':origin[rid],'legacy_review_sha256':lr['content_sha256'],'recomputed_old_legacy_sha256':ol,'recomputed_current_minus_only_null_sha256':nl,'current_official_sha256':nh,'migrated_current_sha256':hr['content_sha256'],'payload_equal_to_original':same_payload,'messages_exact_equal':new['messages']==old['messages'],'original_review_record':lr,'migrated_record':hr})
    else:
        ix=pending.get(rid,{})
        check(ix.get('content_sha256')==nh,'pending index hash mismatch',rid)
        check(ix.get('split')==new['split'] and ix.get('source')==origin[rid],'pending index source/split mismatch',rid)
        check(new['provenance'].get('critic_status')=='unreviewed' and new['provenance'].get('human_review')=='unreviewed' and new['provenance'].get('critic_model') is None,'pending row has approval/PASS',rid)
        check(ix.get('human_review')=='unreviewed','pending index human status altered',rid)
    row_proofs.append({'row_id':rid,'source':origin[rid],'old_full_row_sha256':sha(canonical(old)),'new_full_row_sha256':sha(canonical(new)),'old_official_content_sha256':oh,'new_official_content_sha256':nh,'old_legacy_sha256':ol,'split_before':old['split'],'split_after':new['split'],'family_before':old['scenario_family_id'],'family_after':new['scenario_family_id'],'group_before':old['group_id'],'group_after':new['group_id'],'normalized_review_payload_equal':same_payload,'semantic_user_input_equal':same_input,'wire_user_input_equal':same_raw_input,'assistant_equal':same_answer,'provenance_equal':old['provenance']==new['provenance'],'historical_migration_present':rid in hist,'pending_index_present':rid in pending,'changed_top_level_fields':sorted(k for k in set(old)|set(new) if old.get(k)!=new.get(k))})

check(set(moved)==set(split_log),'logged/actual split change sets differ')
old_wire_only = [rid for rid in wire_only if origin[rid] in {'original900','additional900'}]
check(set(changed_old)==set(old_wire_only)|{'syn-sol-0742'},'old1800 differs beyond 0742 plus documented serialization-only rows',changed_old)
check(len(old_wire_only)==300,'old1800 serialization-only count differs',old_wire_only)
check(approval_changes==['syn-sol-0742'],'provenance differs beyond 0742',approval_changes)
check(not renamed,'family/group IDs renamed',renamed)
check(len(answer_changes)==41,'assistant change count differs',answer_changes)
check(len(semantic_changes)==25,'semantic input change count differs',semantic_changes)
check(len(wire_only)==300,'wire-only serialization count differs',wire_only)
duplicates=[{'normalized_input_sha256':h,'row_ids':ids,'splits':sorted({current[r]['split'] for r in ids})} for h,ids in input_hashes.items() if len(ids)>1]
check(not duplicates,'duplicate normalized SLMRequest inputs',duplicates)
axes={}
for key in ('scenario_family_id','group_id'):
    groups=collections.defaultdict(list)
    for r in current_rows: groups[r[key]].append(r)
    cross={g:[r['id'] for r in rr] for g,rr in groups.items() if len({r['split'] for r in rr})>1}
    check(not cross,'cross split '+key,cross)
    axes[key]={'total':len(groups),'validation':sum(rr[0]['split']=='val_internal' for rr in groups.values()),'cross_split':cross}
selected_proofs=[]
for selected in plan['families']:
    rr=[r for r in current_rows if r['scenario_family_id']==selected['id']]
    old_rr=[r for r in original.values() if r['scenario_family_id']==selected['id']]
    check(len(rr)==len(old_rr)==selected['expected_rows'],'selected family size differs',selected['id'])
    check(all(origin[r['id']]==selected['source'] for r in rr),'selected family source differs',selected['id'])
    check(all(r['split']=='train' for r in old_rr) and all(r['split']=='val_internal' for r in rr),'selected family not whole train-to-val',selected['id'])
    for gid in {r['group_id'] for r in rr}:
        full_current_group=[r for r in current_rows if r['group_id']==gid]
        check(all(r['split']=='val_internal' for r in full_current_group),'selected family group not wholly validation',gid)
    selected_proofs.append({'plan':selected,'actual_rows':len(rr),'row_ids':[r['id'] for r in rr],'original_splits':dict(collections.Counter(r['split'] for r in old_rr)),'current_splits':dict(collections.Counter(r['split'] for r in rr)),'group_ids':sorted({r['group_id'] for r in rr}),'raw_before_after_rows':[{'before':original[r['id']],'after':r} for r in rr]})
check(set(moved)=={r['id'] for r in current_rows if r['scenario_family_id'] in {p['id'] for p in plan['families']}},'moved rows not exactly selected whole families')
check(collections.Counter(r['split'] for r in current_rows)=={'train':5426,'val_internal':774},'split totals differ')
check(axes['scenario_family_id']['total']==433 and axes['scenario_family_id']['validation']==31,'family denominator differs')
check(axes['group_id']['total']==464 and axes['group_id']['validation']==35,'group denominator differs')
for split, pathlabel in [('train','train_export'),('val_internal','val_export')]:
    exported=load(paths[pathlabel]); expected=[r for r in current_rows if r['split']==split]
    check(exported==expected,'data_only export differs from corresponding dataset partition',split)
for label,p in paths.items(): check(sha(p.read_bytes())==input_manifest[label]['sha256'],'input changed during audit',label)
source_split_counts = {label:{'before':dict(collections.Counter(r['split'] for r in rr)), 'after':dict(collections.Counter(current[r['id']]['split'] for r in rr))} for label,rr in source_rows.items()}
jsonl('row_reconciliation_6200.jsonl',row_proofs)
jsonl('migration_proof_1799.jsonl',migration_proofs)
jsonl('selected_families_raw_proof.jsonl',selected_proofs)
jsonl('duplicate_inputs.jsonl',duplicates)
special_id='syn-sol-0742'
dump('excluded_0742_raw_proof.json',{'old_row':original[special_id],'new_row':current[special_id],'old_review':reviews[special_id],'pending_index':pending[special_id],'migration_present':special_id in hist,'proof':next(p for p in row_proofs if p['row_id']==special_id)})
dump('input_manifest.json',input_manifest)
git_checks=[]
for label in ('original900','additional900','additional4000','original900_review','additional900_review','current_contract','current_validator'):
    git_path=str(paths[label].relative_to(ROOT)).replace('\\','/')
    proc=subprocess.run(['git','show',receipt['source_commit']+':'+git_path],cwd=ROOT,capture_output=True)
    item={'name':label,'source_commit':receipt['source_commit'],'git_show_exit':proc.returncode,'git_blob_sha256':sha(proc.stdout) if proc.returncode==0 else None,'working_sha256':input_manifest[label]['sha256'],'byte_equal':proc.returncode==0 and proc.stdout==paths[label].read_bytes()}
    git_checks.append(item)
    check(item['byte_equal'],'source Git preservation differs',label)
dump('source_git_preservation.json',git_checks)
allowed_refs={split:set() for split in ('train','val_internal')}
answer_texts={split:set() for split in allowed_refs}
for row in current_rows:
    req=json.loads(row['messages'][1]['content'])
    allowed_refs[row['split']].update(c['evidence_ref'] for c in req['rag_chunks'] if c['evidence_ref'] in req['allowed_evidence_refs'])
    answer_texts[row['split']].add(row['messages'][2]['content'])
dump('generalization_limits_raw.json',{'allowed_rag_refs_by_split':{k:sorted(v) for k,v in allowed_refs.items()},'shared_allowed_rag_refs':sorted(allowed_refs['train']&allowed_refs['val_internal']),'exact_shared_assistant_strings':sorted(answer_texts['train']&answer_texts['val_internal']),'interpretation':'Shared source facts/principles remain; absence of exact input/answer duplication is not semantic isolation or final-test independence.'})
old_1800_lines={json.loads(x)['id']:x for name in ('original900','additional900') for x in paths[name].read_bytes().splitlines()}
new_lines={json.loads(x)['id']:x for x in paths['dataset'].read_bytes().splitlines()}
check(sum(raw==new_lines[rid] for rid,raw in old_1800_lines.items())==1499,'raw row-line equality count differs')
summary={'audit_kind':'same-family internal provenance/split integrity audit; not new Cross-Model Critic or human approval','dataset_sha256':input_manifest['dataset']['sha256'],'checks_issue_count':len(issues),'issues':issues,'rows':len(current_rows),'source_rows':{k:len(v) for k,v in source_rows.items()},'old1800_full_rows_changed':changed_old,'old1800_raw_identical_rows':1800-len(changed_old),'old1800_semantically_changed_rows':['syn-sol-0742'],'old1800_wire_only_changed_count':len(old_wire_only),'provenance_changes':approval_changes,'family_group_renamed':renamed,'actual_split_moves':len(moved),'old_splits':dict(collections.Counter(r['split'] for r in original.values())),'current_splits':dict(collections.Counter(r['split'] for r in current_rows)),'axes':axes,'migrated_records':len(hist),'historical_migrated_raw_messages_equal_count':sum(p['messages_exact_equal'] for p in migration_proofs),'historical_review_records':len(reviews),'pending_records':len(pending),'assistant_changed_rows':answer_changes,'semantic_input_changed_rows':semantic_changes,'wire_serialization_only_changed_rows':wire_only,'duplicate_normalized_inputs':len(duplicates),'original_validation_to_train_rows':sum(r['split']=='val_internal' and current[r['id']]['split']=='train' for r in original.values()),'approval_newly_created_rows':sum(r['provenance'].get('human_review')!='approved' and current[r['id']]['provenance'].get('human_review')=='approved' for r in original.values()),'definite_new_PASS_created_rows':sum(r['provenance'].get('critic_status')!='PASS' and current[r['id']]['provenance'].get('critic_status')=='PASS' for r in original.values()),'semantic_re_review_performed':False,'training_or_model_inference_performed':False,'scope_limits':['No 6200-row semantic acceptance review','No proof that mutable locked_before_repair flag was independently committed before repair','No unseen-final-test independence: source chunks and general principles may remain shared','Old approvals verified as preserved historical records, not independently re-established human decisions']}
dump('summary.json',summary)
summary['source_split_counts'] = source_split_counts
summary['split_reuse_limit'] = {'additional_solution400_train_to_val_rows':25,'these_rows_originally_training':True,'fresh_base_new_adapter_required_for_not_previously_finetuned_on_these_rows':True,'resuming_prior_2200_adapter_would_not_make_these_25_unseen':True,'actual_training_configuration_or_completed_run_not_verified_by_this_audit':True,'user_training_mode_choice':'not_confirmed','fresh_base_user_approval_obtained':False,'training_executed':False}
summary['scope_limits'].append('If a previous 2200-row adapter/checkpoint is resumed, the 25 solution400 train-to-val rows may already have been used for training; this split is not unseen validation of that adapter. Fresh-base is the preparation assumption, not an executed or approved training run.')
dump('summary.json',summary)
print(json.dumps({k:v for k,v in summary.items() if k not in {'old1800_full_rows_changed','assistant_changed_rows','semantic_input_changed_rows','wire_serialization_only_changed_rows'}},ensure_ascii=False,indent=2))
if issues:
    dump('issues.json',issues)
    sys.exit(1)
