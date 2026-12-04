"""Replay fixed member inputs locally, recording dense candidates and reranked scores."""
import argparse
import json
from pathlib import Path
from hashlib import sha256
from dataclasses import asdict

from beauty_agent.rag.query_builder import build_context_query, build_query
from beauty_agent.rag.runtime import open_retriever
from beauty_agent.v3_contracts import SLMRequest


def fixed_request(row):
    data = dict(row['request'])
    data['rag_chunks'] = []
    data['allowed_evidence_refs'] = [ref for ref in data['allowed_evidence_refs']
                                     if ref.startswith(('catalog:', 'alternative:'))]
    return SLMRequest.model_validate(data)


def collect_queries(dataset, focused):
    queries = set()
    for split in ('train', 'dev', 'test'):
        for line in (dataset / (split + '.jsonl')).read_text().splitlines():
            req = fixed_request(json.loads(line))
            if req.mode != 'solution':
                continue
            if focused:
                from beauty_agent.rag.member_query import member_queries
                values = member_queries(req)
            else:
                values = None
            if values is None:
                values = [build_context_query(req.context) or build_query(req.confirmed_observations, req.product_evidence)]
            queries.update(values)
    return sorted(queries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('dataset', 'config', 'index', 'out'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--focused', action='store_true')
    args = parser.parse_args()
    queries = collect_queries(args.dataset, args.focused)
    args.out.mkdir(parents=True, exist_ok=True)
    rag = open_retriever(args.config, args.index)
    from beauty_agent.rag import qwen, retriever
    identity = sha256(b''.join(p.read_bytes() for p in
        (args.index/'manifest.json', args.config, Path(qwen.__file__), Path(retriever.__file__)))).hexdigest()
    for i, query in enumerate(queries):
        path = args.out / (sha256(query.encode()).hexdigest()+'.json')
        if path.exists():
            old=json.loads(path.read_text())
            if old['identity']==identity and old['query']==query:
                continue
        trace = rag.score_candidates(query)
        selected = [c.evidence_ref for c in rag.select(trace).chunks]
        row = dict(identity=identity,query=query,candidates=[asdict(c) for c in trace.candidates],
                   selected=selected,index_version=rag.index_version)
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(row, ensure_ascii=False, separators=(',',':'))+'\n')
        tmp.replace(path)
        if (i+1)%20==0: print(f'{i+1}/{len(queries)}',flush=True)
    print(f'{len(queries)} distinct queries traced',flush=True)


if __name__=='__main__':
    main()
