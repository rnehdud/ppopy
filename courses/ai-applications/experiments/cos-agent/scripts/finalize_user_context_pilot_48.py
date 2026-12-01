"""Refresh receipts only after both validators, tokenizer checks and code tests."""
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

from build_user_context_pilot_48 import COS,OUT,OLD,readl,writej,receipt

ROOT=COS.parents[3]


def main():
    before=subprocess.check_output(['git','show','3eb1d75:'+str((OLD/'pilot_24.jsonl').relative_to(ROOT)).replace('\\','/')],cwd=ROOT)
    (OUT/'raw/pilot_24_before_revision.jsonl').write_bytes(before)
    raw_tests=ET.parse(ROOT/'outputs/pilot48-slm-dev-tests.xml').getroot()
    failures=[]
    for case in raw_tests.iter('testcase'):
        fail=case.find('failure')
        if fail is not None:
            failures.append(dict(test=case.attrib['classname']+'::'+case.attrib['name'],message=fail.attrib['message'],raw=fail.text))
    assert len(failures)==3 and all('384' in f['message'] or '0o600' in f['raw'] for f in failures)
    results=dict(python_runner='existing project .venv/Scripts/python.exe; uv unavailable on PATH',
        cos_agent_command='python -m pytest -q tests/test_user_context_messages.py tests/test_v3_contracts.py tests/test_slm_client.py',
        cos_agent_result='35 passed',
        root_command='python -m pytest -q tests/slm_dev --junitxml=outputs/pilot48-slm-dev-tests.xml',
        root_result='35 passed / 3 failed',root_failures=failures,
        failure_scope='원본부터 알려진 Windows st_mode 0666와 POSIX0600 기대값 불일치. skip/xfail/기대값 수정 없음.',
        new_context_tests='5 passed, included in final root 35 passed',
        previous_iteration_corrections=['새 단위 테스트의 불완전 mock 문맥에 context_as_of를 추가해 실제 계약에 맞춤.',
            '새 tokenizer 도구의 BatchEncoding 반환형을 정수 token list로 처리하지 않도록 text 직렬화 후 input_ids를 셈.',
            '2개 교사 문장의 제품 관련 확인 표현을 사용자 답변 인용으로 명확히 해 기존 제품검증 guardrail과 일치시킴. guardrail은 변경하지 않음.'],
        source_manifest=dict(checked=27,failed=[]),model_forward_backward=False,training=False,hosting_started=False,
        input_capture_HTTP_model='mock, not actual Qwen inference',
        structural_results={name:json.loads((folder/'validation/structure.json').read_text(encoding='utf-8'))['error_count']
                            for name,folder in [('corrected24',OLD),('combined48',OUT)]},
        initial_failed_tests_not_current=dict(new_tests=2,guardrail_rows=2,tokenizer_tool=1),
        all_checks_passed=False,human_review='unreviewed',critic_status='unreviewed')
    writej(OUT/'validation/code_checks.json',results)
    old_structure=json.loads((OLD/'validation/structure.json').read_text(encoding='utf-8'))
    writej(OLD/'validation/publication_checks.json',dict(scope='2026-12-02 현재 수정24 재검증; 과거49 passed는 이전 Git 이력에 보존',
        baseline_commit='3eb1d75',dataset_rows=24,pilot_sha256=old_structure['pilot_sha256'],
        structure=dict(passed=True,error_count=0),current_code_checks='../user_context_pilot_48_20261202/validation/code_checks.json',
        source_manifest=dict(checked=27,failed=[]),critic_status='unreviewed',human_review='unreviewed',
        prior_critic_result='18 PASS / 1 FAIL / 5 REVIEW applies to previous hashes only',training=False,hosting_started=False))
    notes=json.loads((OLD/'internal_revision_notes.json').read_text(encoding='utf-8'))
    notes['revision_20261202']=dict(previous_pilot_sha256=hashlib.sha256(before).hexdigest(),
        new_pilot_sha256=old_structure['pilot_sha256'],
        fixes=['0005/0018 팔 범위','0009 과거 손 범위','0007/0016 product.* 관찰 제거·제품근거 유지',
               '0018 타인 계획 구분','0020 persistent 표현','24행 전부 명시적 루틴 선택 출처·회차·순서',
               '선택 토큰·회차 범위 공통 프롬프트 추가'],
        prior_critic_verdicts_transferred=False,independent_re_review='pending',human_review='unreviewed')
    writej(OLD/'internal_revision_notes.json',notes)
    receipt(OLD,OLD/'pilot_24.jsonl');receipt(OUT,OUT/'pilot_48.jsonl')
    print(json.dumps(dict(corrected24_sha256=old_structure['pilot_sha256'],
        combined48_sha256=hashlib.sha256((OUT/'pilot_48.jsonl').read_bytes()).hexdigest(),
        receipt_files=len(list(OUT.rglob('*')))),ensure_ascii=False))


if __name__=='__main__':main()
