"""추가 4,000턴의 공통 직렬화·검수 해시. 생성/검수/사람 승인은 서로 달라요."""
from __future__ import annotations
import hashlib
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

COS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(COS), str(COS / 'scripts')]
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.v3_contracts import SLMRequest
from validate_qlora_dataset import compute_row_content_sha256

BASE = COS / 'data/qlora/v2/additional_4000_20261129'
POOL = {c['evidence_ref']: c for c in map(json.loads, (COS / 'data/rag/chunks.jsonl').read_text(encoding='utf-8').splitlines())}
INVARIANTS = dict(mode='development_preview', production_enabled=False, requires_approval=True, saved=False)
BASE_COMMIT = 'c6b9b26109958d4df8da4ae8d8e447d65fca9f42'


def obs(key, value=None, *, state=None, confirmed=None):
    state = state or ('unknown' if value is None else 'known')
    return dict(variable_id=key, state=state, value=value, source='synthetic_fixture',
                confirmed_by_user=(state == 'known') if confirmed is None else confirmed)


def product(product_id, label_guidance='', *, version='fixture-1', status='verified', **fields):
    return dict(product_id=product_id, version=version, status=status, synthetic_product=True,
                label_guidance=label_guidance, evidence_ref=f'catalog:{product_id}@{version}', **fields)


def solution_answer(core, reason, limitations):
    return f'### 핵심 안내\n{core}\n\n### 근거 및 이유\n{reason}\n\n### 확인이 필요한 한계\n{limitations}'


def hold_answer(reason, next_step):
    return f'### 개별 권고 보류 안내\n{reason}\n\n### 필요한 다음 단계\n{next_step}'


def make_row(row_id, *, mode, domain, family, split, observations, answer,
             refs=(), distractor_refs=(), products=(), hard_negative_type=None,
             title=None, source_plan_id=None, generator='unassigned'):
    observations = {k: deepcopy(v) if isinstance(v, dict) and 'variable_id' in v else obs(k, v)
                    for k,v in observations.items()}
    products = list(deepcopy(products))
    refs, distractor_refs = list(refs), list(distractor_refs)
    assert set(refs).isdisjoint(distractor_refs)
    assert mode in ('solution', 'hold') and split in ('train', 'val_internal')
    assert mode == 'solution' or not refs and not distractor_refs
    # 미확인 제품의 catalog는 절대 허용 인용 목록에 넣지 않아요.
    allowed = refs + [p['evidence_ref'] for p in products if p.get('status') == 'verified'] if mode == 'solution' else []
    chunks = [deepcopy(POOL[r]) for r in refs + distractor_refs] if mode == 'solution' else []
    req = SLMRequest(mode=mode, confirmed_observations=observations, product_evidence=products,
                     rag_chunks=chunks, allowed_evidence_refs=allowed, distractor_refs=distractor_refs)
    bucket = 'hold' if mode == 'hold' else 'unknown_or_version' if hard_negative_type == 'version_mismatch_or_unknown' else 'distractor_or_defense' if hard_negative_type else 'normal_guidance'
    return dict(id=row_id, scenario_id=f'add4k-{row_id}', group_id=family, scenario_family_id=family,
                split=split, mode=mode, reference_domain=domain,
                domains=['general_safety' if domain in ('storage_label','hold','general_safety') else domain],
                card_ids=[], pilot_bucket=bucket, is_hard_negative=hard_negative_type is not None,
                hard_negative_type=hard_negative_type,
                chunk_origins={c['evidence_ref']:'reference_excerpt' for c in chunks},
                messages=build_messages(req)+[dict(role='assistant',content=answer)],
                allowed_evidence_refs=allowed, distractor_refs=distractor_refs,
                provenance=dict(source_origin='new_synthetic', source_scenario_id=None, source_turn_id=None,
                                generator_model='gpt-6', generator_variant='unknown', generator_role=generator,
                                critic_model=None, critic_status='unreviewed', human_review='unreviewed',
                                base_commit=BASE_COMMIT, source_plan_id=source_plan_id),
                runtime_invariants=INVARIANTS, title=title or source_plan_id or row_id)


def row_hash(row):
    return compute_row_content_sha256(SLMRequest.model_validate_json(row['messages'][1]['content']),
        row['messages'][2]['content'], card_ids=row.get('card_ids',[]), chunk_origins=row['chunk_origins'],
        is_hard_negative=row['is_hard_negative'], hard_negative_type=row['hard_negative_type'])


def review_request(row):
    return dict(row_id=row['id'], content_sha256=row_hash(row), title=row['title'],
                scenario_family_id=row['scenario_family_id'], split=row['split'], mode=row['mode'],
                source_plan_id=row['provenance'].get('source_plan_id'),
                request=SLMRequest.model_validate_json(row['messages'][1]['content']).model_dump(mode='json'),
                assistant=row['messages'][2]['content'], card_ids=row.get('card_ids',[]),
                chunk_origins=row['chunk_origins'], is_hard_negative=row['is_hard_negative'],
                hard_negative_type=row['hard_negative_type'], review_status='unreviewed')


def write_json(path, data, *, jsonl=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in data) if jsonl else json.dumps(data,ensure_ascii=False,indent=2)+'\n'
    path.write_text(text,encoding='utf-8',newline='\n')


def write_batches(owner, rows, *, expected=2000):
    assert len(rows) == expected
    assert len({r['id'] for r in rows}) == expected
    for i in range(0, len(rows),25):
        batch = i//25+1
        write_json(BASE/f'shards/{owner}_batch_{batch:03d}.jsonl', rows[i:i+25], jsonl=True)
        write_json(BASE/f'reviews/requests/{owner}_batch_{batch:03d}.jsonl', [review_request(r) for r in rows[i:i+25]], jsonl=True)
    return [row_hash(r) for r in rows]
