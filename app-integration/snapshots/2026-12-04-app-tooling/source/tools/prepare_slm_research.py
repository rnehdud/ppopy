"""Rebuild reviewed SFT candidates using the pinned live serving projection."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from package_routine_sessions import SLMRequest, build_messages, digest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'data/afa/routine_sessions_v4'


def read(path):
    return [json.loads(line) for line in path.open()]


def schedules(request):
    """Assign explicitly synthetic weekdays only where the source has none."""
    request = deepcopy(request)
    rows = request['context']['routine_configuration']
    signature = digest(rows)
    changes = []
    for row in rows:
        if row.get('weekly_plan') is not None:
            continue
        count = row.get('frequency')
        slot = row.get('schedule')
        if row.get('frequency_unit') != 'days_per_week' or str(count) not in '1234567' or slot not in ('morning', 'evening', 'both'):
            continue
        count = int(count)
        offset = int(sha256((signature + row['id']).encode()).hexdigest()[:8], 16) % 7
        days = sorted({(offset + i * 7 // count) % 7 + 1 for i in range(count)})
        row['weekly_plan'] = {'mode': 'daily' if count == 7 else 'weekdays',
                              'am': days if slot in ('morning', 'both') else [],
                              'pm': days if slot in ('evening', 'both') else []}
        changes.append({'row': row['id'], 'synthetic_weekly_plan': row['weekly_plan']})
    return request, changes


def write(path, rows):
    path.write_text(''.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) + '\n' for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    sources = {r['case_id']: r for r in read(SOURCE / 'sources.jsonl')}
    refs = {r['case_id']: r for r in read(SOURCE / 'reference_responses.jsonl')}
    criteria = {r['case_id']: r for r in read(SOURCE / 'criteria.jsonl')}
    system_hash = json.loads((ROOT / 'tools/modal_slm/config.json').read_text())['system_sha256']
    candidates = defaultdict(list)
    exports = []
    for split in ('train', 'dev'):
        for old in read(SOURCE / (split + '.jsonl')):
            case = old['case_id']
            source = sources[case]
            request, assignments = schedules(old['request'])
            messages = build_messages(SLMRequest.model_validate(request), profile='qwen35-routine-v4')
            assert sha256(messages[0]['content'].encode()).hexdigest() == system_hash
            row = dict(case_id=case, family_id=source['family'], topic=source['topic'],
                       split='validation' if split == 'dev' else 'train', request=request,
                       messages=messages, input_sha256=digest(messages),
                       rubric=criteria[case]['rubric'], synthetic_assignments=assignments)
            if split == 'dev':
                exports.append(row)
                continue
            if case not in refs or source['topic'] == 'toner':
                continue
            categories = {p['category'] for p in request['product_evidence']}
            if not {'cleanser', 'moisturizer'} <= categories:
                continue
            final = refs[case]['final']
            allowed = set(request['allowed_evidence_refs'])
            assert set(final['cited_evidence_refs']) <= allowed
            group = 'hold' if request['mode'] == 'hold' else 'rag' if request['rag_chunks'] else 'no_rag'
            row.update(reference=final, structured_target=refs[case]['structured_target'], group=group,
                       target_reviewed=False)
            candidates[group].append(row)
    chosen = []
    for group, quota in [('rag', 160), ('no_rag', 40), ('hold', 56)]:
        buckets = defaultdict(list)
        for row in sorted(candidates[group], key=lambda r: digest(['slm-sft-42', r['case_id']])):
            buckets[row['topic']].append(row)
        selected = []
        repetitions = Counter()
        while len(selected) < quota:
            progress = False
            for topic in sorted(buckets):
                bucket = buckets[topic]
                while bucket and repetitions[bucket[0]['reference']['content']] >= 8:
                    bucket.pop(0)
                if bucket and len(selected) < quota:
                    row = bucket.pop(0)
                    selected.append(row)
                    repetitions[row['reference']['content']] += 1
                    progress = True
            if not progress:
                raise ValueError(f'Insufficient reviewed candidates for {group}: {len(selected)}/{quota}')
        chosen.extend(selected)
    assert len(chosen) == 256
    assert not ({r['family_id'] for r in chosen} & {r['family_id'] for r in exports})
    write(args.out / 'train_candidates.jsonl', chosen)
    write(args.out / 'validation.jsonl', exports)
    grader = []
    for row in chosen:
        src = sources[row['case_id']]
        answers = {'context.concern': src['concern'], 'context.discomfort': src['context']['discomfort']}
        answers.update({q['id']: q['answer'] for q in src['questions']})
        grader.append(dict(data_kind='synthetic_only', case_id=row['case_id'], request=row['request'],
                           final=row['reference'], source=dict(answers=answers, catalog_versions=src['product_versions']),
                           rubric=row['rubric']))
    write(args.out / 'reference_grade_input.jsonl', grader)
    manifest = dict(train_candidates=len(chosen), validation=len(exports),
                    train_topics=dict(Counter(r['topic'] for r in chosen)),
                    groups=dict(Counter(r['group'] for r in chosen)),
                    target_review='Pending independent reference review before SFT export',
                    source_manifest_sha256=sha256((SOURCE / 'manifest.json').read_bytes()).hexdigest())
    (args.out / 'preparation.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == '__main__':
    main()
