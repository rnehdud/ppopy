"""Ground checked target templates in their exact facts and refreshed retrieval.

This is an AI-reviewed silver training set, not clinician-authored ground truth.
It is separate from the held-out evaluation rubric and model output.
"""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

from package_routine_sessions import build_messages, SLMRequest, SLMResponse, HardSafetyGuardrail, extract_citations, digest
from tools.slm_grade import origin_check

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'build/slm-training-20261202/data'


def read(path):
    return [json.loads(line) for line in path.open()]


def main():
    rows = read(DATA / 'train_candidates.jsonl')
    origins = {r['case_id']: r for r in read(DATA / 'reference_grade_input.jsonl')}
    refreshed = {r['case_id']: r['request'] for r in read(DATA.parent / 'train-retrieval-final/train.jsonl')}
    sft, reviewed, audits = [], [], []
    for old in rows:
        row = deepcopy(old)
        case = row['case_id']
        origin = origin_check(origins[case]['source'], old['request'])
        assert origin['status'] == 'pass', (case, origin)
        details = old['request']['context']['scoped_answers']
        text = row['reference']['content']
        bound_facts = {}
        for item in row['structured_target']['items']:
            for key in item['fact_keys']:
                assert key in details, (case, key)
                bound_facts[key] = details[key]
            assert set(item['product_ids']) <= {p['product_id'] for p in old['request']['product_evidence']}
        # These templates were reviewed against the displayed Korean answers and
        # the full retrieved passages. Preserve exact bindings for every row.
        fact_values = {f['raw_value'] for f in bound_facts.values() if isinstance(f['raw_value'], str)}
        checks = [('사용을 시작한 뒤', {'started'}), ('사용을 늘린 뒤', {'increased'}),
                  ('평소에도 이번에도 편안', {'comfortable'}), ('얼굴을 세게 문지른', {'strong', 'rub'}),
                  ('수건으로 얼굴을 비볐', {'towel', 'rubbing_strongly'}),
                  ('물이 뜨겁게', {'hot'}), ('그날은 해당 선크림을 쓰지', {'unused'}),
                  ('같은 부위에 겹쳐 바르지', {'no'})]
        for phrase, expected in checks:
            if phrase in text:
                assert fact_values & expected, (case, phrase, fact_values)
        changes = []
        request = refreshed[case]
        if row['topic'] == 'sun_removal':
            changes.append('authored_existing_removal_intent_as_current_focus;removed_retired_label_question')
            method = next(f['raw_value'] for k, f in details.items() if k.startswith('removal_method:'))
            if method == 'foam':
                assert 'ref:cleansing-101' in request['allowed_evidence_refs']
                text = ('클렌징폼으로 선크림을 지웠다고 했어요. 비내수성 선크림은 폼 클렌저로 한 번 세안해 제거할 수 있었다는 연구가 있어, '
                        '선크림을 발랐다는 이유만으로 이중 세안을 더할 필요는 없어요. 다만 이 자료는 특정 제품을 시험한 결과이며, '
                        '지금 제품의 내수성이나 완전 제거를 보장하는 근거는 아니에요. [ref:cleansing-101]')
                changes.append('foam_conditional_removal_without_unnecessary_double_cleanse')
            elif method == 'water':
                text = ('클렌징 워터라는 세정 제품으로 지웠다고 했어요. 맹물로 헹군 것과는 다른 사용 경험이에요. '
                        '세정제의 용도와 헹굼 또는 닦아내는 사용법에 맞춰 사용하되, 이 답만으로 클렌징폼까지 덧붙여야 한다고 단정할 수는 없어요. '
                        '세안법은 지울 제품의 제형과 사용한 세정제의 안내에 따라 달라져요. [ref:cleansing-001]')
                changes.append('micellar_product_distinction_without_unjustified_extra_cleanse')
        if row['topic'] == 'layering' and '두 제품을 같은 얼굴 부위에 겹쳐' in text:
            assert any(f['raw_value'] == 'dryness' for f in details.values())
            text = text.replace('그 부위에서는 두 제품을 겹쳐 바르는 것을 피하고',
                                '당김을 느낀 부위에서는 당분간 두 제품을 겹쳐 바르는 것을 피하고')
            changes.append('temporary_condition_instead_of_unqualified_pair_ban')
        request_model = SLMRequest.model_validate(request)
        refs = extract_citations(text)
        assert set(refs) <= set(request['allowed_evidence_refs']), (case, refs)
        final = SLMResponse(mode=request['mode'], content=text, cited_evidence_refs=refs)
        guard = HardSafetyGuardrail(strict_evidence=True).validate(request_model, final)
        assert guard.passed, (case, guard.flags)
        messages = build_messages(request_model, profile='qwen35-routine-v4')
        row.update(request=request, messages=messages, input_sha256=digest(messages),
                   reference=final.model_dump(), target_reviewed=True,
                   target_review_method='verified_by_automation: template_and_exact_source_evidence_binding')
        # Keep the original rubric only as history; it is not the final-test rubric.
        row['original_rubric'] = row.pop('rubric')
        row['target_changes'] = changes
        reviewed.append(row)
        sft.append(dict(id=case, family_id=row['family_id'], split='train', target_reviewed=True,
                        messages=messages + [{'role':'assistant', 'content':text}]))
        audits.append(dict(case_id=case, source_check=origin, bound_facts=bound_facts,
                           evidence_refs=refs, target_sha256=sha256(text.encode()).hexdigest(),
                           edits=changes, reviewed_by='automation', clinical_ground_truth=False))
    assert len(sft) == 256
    assert not ({r['family_id'] for r in sft} & {r['family_id'] for r in read(DATA/'validation.jsonl')})
    for name, values in [('sft256.jsonl', sft), ('train_reviewed.jsonl', reviewed), ('target_audit.jsonl', audits)]:
        (DATA/name).write_text(''.join(json.dumps(r, ensure_ascii=False, separators=(',',':'))+'\n' for r in values))
    summary = dict(examples=len(sft), sha256=sha256((DATA/'sft256.jsonl').read_bytes()).hexdigest(),
                   reviewed_by='automation', clinician_review=False,
                   target_templates=len({re.sub('‘[^’]*’','‘제품’',r['reference']['content']) for r in reviewed}),
                   changed_targets=sum(bool(a['edits']) for a in audits),
                   groups=dict(Counter(r['group'] for r in reviewed)),
                   evidence='Full source bindings and passage keys in target_audit.jsonl; model judge is diagnostic only')
    (DATA/'target_review.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
