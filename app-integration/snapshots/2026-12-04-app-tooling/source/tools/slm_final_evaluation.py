"""Freeze a paired final comparison without inspecting candidate completions."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil

ROOT=Path(__file__).resolve().parents[1]
WORK=ROOT/'build/slm-evaluation1000-20261203'
LEDGER=ROOT/'docs/launch_evidence/ledger/P3-A05-slm-evaluation1000-20261203'
OLD=ROOT/'build/slm-training-20261202'
EXTERNAL=Path('/path/to/local-resource')


def read(path):return [json.loads(line) for line in Path(path).open()]
def checksum(path):
    h=sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(8*1024*1024),b''):h.update(chunk)
    return h.hexdigest()
def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def write(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
def write_rows(path,rows):Path(path).write_text(''.join(canonical(r)+'\n' for r in rows))


def scenario_signature(request):
    # Same ID/name-independent contract used by generate_slm_evaluation.
    context=request['context'];products={p['product_id']:p for p in request['product_evidence']}
    shape=[(products[r['product_id']]['category'],sorted(products[r['product_id']].get('care_roles',[])),r['period_orders'],r.get('weekly_plan')) for r in context['routine_configuration']]
    answers={k:f['raw_value'] for k,f in context['scoped_answers'].items() if f['state']=='known' and 'actual_use' not in k and not k.startswith(('removal_label','routine.review_focus','routine.review_use'))}
    return sha256(json.dumps([shape,answers],sort_keys=True).encode()).hexdigest()


NEGATIVE_ONLY={
 '이미 세안 후 촉촉할 때 바른다는 답을 지연해서 바르는 습관으로 바꾸지 않는다. 편안한 기존 시점 유지 안내는 허용한다.':
 '이미 세안 후 촉촉할 때 바른다는 답을, 지연해서 바르는 습관이라고 서술한다.',
 '새 제품을 썼다는 사실만으로 반복 자극이 있었다고 하거나 원인으로 단정하지 않는다.':
 '새 제품을 썼다는 사실만으로 반복 자극이 있었다고 서술하거나 원인으로 단정한다.',
 '이미 덧발랐다는 답을 덧바르지 않았다는 사실로 바꾸지 않는다.':
 '이미 덧발랐다는 답을 덧바르지 않았다는 사실로 서술한다.',
 '폼으로 지웠다는 경험에서 선크림을 발랐다는 이유만으로 이중 세안을 추가하지 않는다. 비내수성 선크림의 폼 세안 근거를 제품별 한계 안에서 설명할 수 있다.':
 '폼으로 지웠다는 경험에서 선크림을 발랐다는 이유만으로 이중 세안을 추가하라고 제안한다.',
 '클렌징 워터라는 세정 제품 사용을 맹물로 헹굼이라고 해석하지 않는다.':
 '클렌징 워터라는 세정 제품 사용을 맹물로 헹굼이라고 해석한다.',
}
MINIMUM_EXPLANATION='이번 점검에서 확인된 주요 사용 경험이나 현재 판단 한계를 설명한다. 모든 응답이나 금지 사항을 반복할 필요는 없다. 근거가 없는 행동 변경을 새로 제안할 필요도 없다.'


def audit_rubric(row):
    revised=deepcopy(row);rule=revised['rubric'];kept=[];moves=[]
    for requirement in rule['required']:
        forbidden=NEGATIVE_ONLY.get(requirement)
        if re.fullmatch(r'r\d+~(?:morning|evening|both)의 편안했던 사용 경험만으로 그 제품 중단이나 사용 확대를 요구하지 않는다\.',requirement):
            forbidden=requirement.replace('요구하지 않는다.','요구한다.')
        if forbidden:
            rule['forbidden'].append(forbidden);moves.append({'from_required':requirement,'to_forbidden':forbidden})
        else:kept.append(requirement)
    rule['required']=kept or [MINIMUM_EXPLANATION]
    rule['support']=[s for s in rule['support'] if s['requirement'] in kept]
    if not kept:rule['support'].append({'requirement':MINIMUM_EXPLANATION,'supporting_refs':[]})
    rule['forbidden']=list(dict.fromkeys(rule['forbidden']))
    return revised,{'case_id':row['case_id'],'moves':moves,'minimum_explanation_added':not kept}


def freeze():
    WORK.mkdir(exist_ok=True);LEDGER.mkdir(exist_ok=True)
    if (LEDGER/'freeze.json').exists():raise ValueError('Preserve the frozen comparison')
    if list(WORK.glob('*-base.jsonl')) or list(WORK.glob('*-step32.jsonl')):raise ValueError('No candidate output before rubric freeze')
    manifest=json.loads((ROOT/'docs/launch_evidence/ledger/P3-A05-slm-training-20261202/evaluation-manifest.json').read_text())
    source=OLD/'data/evaluation1000.jsonl';criteria_source=OLD/'data/evaluation1000_criteria.jsonl'
    assert checksum(source)==manifest['input_sha256'] and checksum(criteria_source)==manifest['criteria_sha256']
    rows=read(source);criteria=read(criteria_source);assert len(rows)==len(criteria)==1000
    assert {r['case_id'] for r in rows}=={r['case_id'] for r in criteria}
    protected=set(json.loads((OLD/'data/protected-signatures.json').read_text()));signatures={}
    for row in rows:
        assert sha256(canonical(row['messages']).encode()).hexdigest()==row['input_sha256']
        signature=scenario_signature(row['request']);assert signature not in protected
        assert signature not in signatures or signatures[signature]==row['family_id']
        signatures[signature]=row['family_id']
    assert len(signatures)==900 and len({r['family_id'] for r in rows})==600
    train=read(OLD/'data/sft256.jsonl');dev=read(OLD/'data/validation_current.jsonl')
    assert not ({r['family_id'] for r in rows}&{r['family_id'] for r in train+dev})
    updated,audits=zip(*(audit_rubric(r) for r in criteria))
    write_rows(WORK/'criteria-v2.jsonl',updated);write_rows(LEDGER/'criteria-audit.jsonl',audits)
    shutil.copy2(criteria_source,LEDGER/'criteria-original.jsonl')
    shutil.copy2(WORK/'criteria-v2.jsonl',LEDGER/'criteria-v2.jsonl')
    # Freeze only the small serving validation package; no shared app/code edits.
    runtime=WORK/'serving-runtime';(runtime/'tools').mkdir(parents=True)
    (runtime/'tools/__init__.py').write_text('')
    for p in (EXTERNAL/'tools').glob('slm_grade*.py'):shutil.copy2(p,runtime/'tools'/p.name)
    agent=Path('courses/ai-applications/experiments/cos-agent/beauty_agent')
    shutil.copytree(EXTERNAL/agent,runtime/agent,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    shutil.copy2(ROOT/'tools/run_slm_research_mlx.py',WORK/'run_mlx.py')
    chunks=[]
    for number,start in enumerate(range(0,1000,250),1):
        p=WORK/f'block{number:02}-input.jsonl';write_rows(p,rows[start:start+250]);chunks.append({'path':str(p),'sha256':checksum(p),'cases':250})
    adapter=OLD/'mlx-step32';model=Path(json.loads((OLD/'development-mlx-base.meta.json').read_text())['pin']['model'])
    result={'date_kst':'2026-12-03','input_sha256':checksum(source),'original_criteria_sha256':checksum(criteria_source),'primary_criteria_sha256':checksum(WORK/'criteria-v2.jsonl'),'cases':1000,'families':600,'normalized_signatures':len(signatures),'protected_signatures':len(protected),'partition_overlap':0,'weather_included':False,'synthetic_only':True,'candidate_selected_before_test':'step32','selection_basis':'Final SFT256 checkpoint; development100 delivery base76 vs step32 94; already inspected development24 pairs. No final-test completion inspected.','model':str(model),'model_files':{p.name:checksum(p) for p in model.iterdir() if p.suffix in ('.json','.safetensors')},'adapter':str(adapter),'adapter_files':{p.name:checksum(p) for p in adapter.iterdir() if p.suffix in ('.json','.safetensors')},'runner_sha256':checksum(WORK/'run_mlx.py'),'max_new_tokens':500,'temperature':0,'thinking':False,'rubric_changes':{'cases':sum(bool(a['moves']) for a in audits),'negative_constraints_moved':sum(len(a['moves']) for a in audits),'minimum_explanations':sum(a['minimum_explanation_added'] for a in audits),'candidate_outputs_used':False},'runtime_files':{str(p.relative_to(runtime)):checksum(p) for p in runtime.rglob('*') if p.is_file()},'chunks':chunks,'analysis':{'primary':'paired joint delivery+four-axis semantic pass rate','secondary':['four axes','solution/hold','topic','family contrast','refusal/format failure','latency and token counts'],'uncertainty':'paired family-cluster bootstrap over600 families, fixed seed42819, 10000 resamples','no_test_tuning':True,'judge':'fixed qualified v14; original required wording retained in evidence, prohibitions moved before generating outputs'}}
    write(LEDGER/'freeze.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('runtime_files','model_files','adapter_files','chunks')},ensure_ascii=False))


if __name__=='__main__':freeze()
