"""Paired local replay. Reuse model scores only for identical queries and index/config."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from beauty_agent.rag import qwen, retriever, runtime
from beauty_agent.rag.handoff import prepare_rag_input
from beauty_agent.rag.member_query import select_member
from beauty_agent.rag.query_builder import build_context_query, build_query
from beauty_agent.v3_contracts import RetrievalResult
from package_routine_sessions import target
from routine_action_evidence import reviewed_refs
from routine_session_targets import criteria
from trace_routine_retrieval import fixed_request


def records(path):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == len({row['case_id'] for row in rows})
    return {row['case_id']: row for row in rows}


class ScoredIndex:
    layer2_selections = ()

    def __init__(self, config_path, index, trace_dir, focused):
        cfg = runtime.load_config(config_path)
        self.entries = {e.chunk.evidence_ref: e.chunk for e in runtime.runtime_entries(cfg)}
        manifest = json.loads((index/'manifest.json').read_text())
        assert list(self.entries) == manifest['refs']
        identity = sha256(b''.join(p.read_bytes() for p in (index/'manifest.json', config_path,
                            Path(qwen.__file__), Path(retriever.__file__)))).hexdigest()
        self.cache = {}
        versions = set()
        for path in trace_dir.glob('*.json'):
            row = json.loads(path.read_text())
            assert row['identity'] == identity and sha256(row['query'].encode()).hexdigest() == path.stem
            ranked = sorted(row['candidates'], key=lambda c:(-c['rerank_score'],-c['dense_score'],c['evidence_ref']))
            assert row['selected'] == [c['evidence_ref'] for c in ranked if c['rerank_score'] >= cfg.threshold][:5]
            self.cache[row['query']] = row
            versions.add(row['index_version'])
        self.version, = versions
        self.focused = focused
        self.traces = []

    def retrieve(self, query, *, top_k):
        row = self.cache[query]
        self.traces.append(row)
        return RetrievalResult(chunks=[self.entries[ref] for ref in row['selected'][:top_k]],
                               index_version=self.version, retriever_backend='faiss')

    def legacy(self, req, *, top_k):
        if req.mode != 'solution':
            return RetrievalResult(chunks=[], index_version=self.version, retriever_backend='faiss')
        return self.retrieve(build_context_query(req.context) or build_query(req.confirmed_observations,req.product_evidence), top_k=top_k)

    def retrieve_for_request(self, req, *, top_k):
        self.traces = []
        if self.focused:
            return select_member(req, self.retrieve, self.legacy, index_version=self.version, backend='faiss', top_k=top_k)
        return self.legacy(req, top_k=top_k)


def missing_class(advice, row, old_index, candidates):
    accepted = {ref for a in advice for ref in reviewed_refs(row, a)}
    original = accepted & old_index.keys()
    if original:
        return 'existing_dense_miss' if not original & candidates else 'existing_rerank_miss'
    if accepted:
        return 'added_external_reference'
    if all(not a.needs_literature and a.products for a in advice):
        return 'confirmed_facts_and_catalog_suffice'
    if row['topic']=='recent_change':
        return 'routine_edit_or_unknown_no_clinical_claim'
    return 'insufficient_direct_evidence'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for n in ('original','old-index','work','ledger'):
        parser.add_argument('--'+n, type=Path, required=True)
    args = parser.parse_args()
    root, work = args.original, args.work
    manifest = json.loads((root/'manifest.json').read_text())
    assert all(sha256((root/name).read_bytes()).hexdigest() == checksum
               for name, checksum in manifest['sha256'].items())
    args.ledger.mkdir(parents=True,exist_ok=True)
    for d in ('families','prepared'):
        (work/d).mkdir(exist_ok=True)
    arms = {}
    for c, config, idx, traces in [(0,'qwen_preview.json',args.old_index,'base'),
                                  (1,'qwen_member_v2.json',work/'index-v2','expanded')]:
        for q in (0,1):
            arms[f'Q{q}C{c}'] = ScoredIndex(runtime.DATA/config,idx,work/traces,q)
    baseline = records(root/'baseline.jsonl')
    src = records(root/'sources.jsonl')
    old_targets = records(root/'criteria.jsonl')
    summary = defaultdict(Counter)
    topics = defaultdict(Counter)
    reasons, exclusions = Counter(),Counter()
    audit = []
    sources, ready = [], []
    for split in ('train','dev','test'):
        for key, wire in records(root/(split+'.jsonl')).items():
            fixed = fixed_request(wire)
            s = src[key]
            assert s['split'] == split
            row = dict(case_id=key,family=s['family'],topic=s['topic'],variant=s['variant'],
                       baseline=baseline[key]['actions'], request=fixed.model_dump(exclude_unset=True),
                       source={n:s[n] for n in ('concern','context','day','policy','portfolio','questions')})
            sources.append(row)
            _, advice = criteria(row)
            event = dict(case_id=key,split=split,topic=s['topic'],mode=fixed.mode,arms={})
            for name, arm in arms.items():
                req = prepare_rag_input(fixed, arm).request
                chunks = [c.evidence_ref for c in req.rag_chunks]
                accepted = {ref for a in advice for ref in reviewed_refs(row,a)}
                _, items, final, _ = target(row, req, reviewed_refs)
                _, _, legacy_target, _ = target(row, req)
                count = summary[name]
                count['sessions'] += 1
                count['retrieved'] += bool(chunks)
                count['eligible'] += bool(final)
                count['eligible_old_mapping'] += bool(legacy_target)
                count['solution_eligible'] += bool(final) and req.mode == 'solution'
                count['in_'+split] += bool(final)
                count['train_solution'] += bool(final) and split=='train' and req.mode=='solution'
                count['with_matched_reference'] += bool(accepted & set(chunks))
                count['with_all_required_citations'] += bool(chunks and final)
                count['retrieved_unmatched_only'] += bool(chunks and not accepted.intersection(chunks))
                count['candidate_chunks'] += len(chunks)
                count['candidate_chunks_action_matched'] += len(accepted.intersection(chunks))
                candidates = {c['evidence_ref'] for t in arm.traces for c in t['candidates']}
                result = dict(chunks=chunks,eligible=bool(final),eligible_old_mapping=bool(legacy_target),
                              action_refs=[i['evidence_refs'] for i in items],
                              query_hashes=[sha256(t['query'].encode()).hexdigest() for t in arm.traces])
                event['arms'][name] = result
                if name=='Q0C0':
                    assert chunks == [c['evidence_ref'] for c in wire['request']['rag_chunks']],key
                    assert bool(legacy_target) == (old_targets[key]['reference_status']=='validated_silver'),key
                    if fixed.mode=='solution' and not chunks:
                        event['baseline_miss'] = missing_class(advice,row,arm.entries,candidates)
                        reasons[event['baseline_miss']] += 1
                if name=='Q1C1':
                    event['eligible_v1'] = old_targets[key]['reference_status']=='validated_silver'
                    event['eligible_v2'] = bool(final)
                    topics[s['topic']]['old'] += event['eligible_v1']
                    topics[s['topic']]['new'] += bool(final)
                    topics[s['topic']]['retrieved'] += bool(chunks)
                    if not final:
                        if accepted and accepted.intersection(candidates):
                            reason='direct_evidence_below_cutoff_or_top_k'
                        elif accepted:
                            reason='direct_evidence_outside_candidates'
                        else:
                            reason=missing_class(advice,row,{},set())
                        exclusions[(s['topic'],reason)]+=1
                    # Preserve the frozen input's original field order and optional keys.
                    out = dict(wire['request'])
                    out['rag_chunks'] = [c.model_dump(mode='json',exclude_none=True) for c in req.rag_chunks]
                    out['allowed_evidence_refs'] = req.allowed_evidence_refs
                    ready.append(dict(case_id=key, request=out))
            audit.append(event)
    def write(path, rows):
        path.write_text(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in rows))
    sources.sort(key=lambda r:r['case_id'])
    ready.sort(key=lambda r:r['case_id'])
    write(work/'families/fixed.jsonl', sources)
    write(work/'prepared/fixed.jsonl', ready)
    write(args.ledger/'cases.jsonl',audit)
    delta=Counter('retained' if x['eligible_v1'] and x['eligible_v2'] else 'new' if x['eligible_v2']
                  else 'lost' if x['eligible_v1'] else 'neither' for x in audit)
    report=dict(arms=summary,baseline_missing=reasons,change=delta,topics=topics,
                exclusions=[dict(topic=k[0],reason=k[1],n=n) for k,n in sorted(exclusions.items())])
    (args.ledger/'comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
