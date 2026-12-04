"""Retrieve once per distinct production query with a pinned on-disk local cache."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from beauty_agent.rag import query_builder, retriever as retriever_module, runtime
from beauty_agent.rag.handoff import prepare_rag_input
from beauty_agent.v3_contracts import RetrievalResult, SLMRequest


def fingerprint(index, config_path=None):
    h = sha256()
    for path in (index/'manifest.json', (config_path or runtime.DATA/'qwen_preview.json'), Path(retriever_module.__file__),
                 Path(query_builder.__file__), Path(runtime.__file__).with_name('qwen.py')):
        h.update(path.read_bytes())
    return h.hexdigest()


def cached_retriever(index, cache, config_path=None):
    rag = runtime.open_retriever(config_path or runtime.DATA/'qwen_preview.json', index)
    retrieve = rag.retrieve
    db = sqlite3.connect(cache)
    db.execute('create table if not exists results (config text, query text, k integer, result text, primary key(config,query,k))')
    config = fingerprint(index, config_path)
    def lookup(query, *, top_k):
        key = (config, query, top_k)
        row = db.execute('select result from results where config=? and query=? and k=?', key).fetchone()
        if row:
            return RetrievalResult.model_validate_json(row[0])
        result = retrieve(query,top_k=top_k)
        db.execute('insert into results values(?,?,?,?)', (*key,result.model_dump_json()))
        db.commit()
        return result
    rag.retrieve = lookup
    return rag, db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--families',type=Path,required=True)
    parser.add_argument('--index',type=Path,required=True)
    parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--config',type=Path)
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    rag,db=cached_retriever(args.index,args.cache,args.config)
    done=set()
    count=0
    while paths := sorted(set(args.families.glob('*.jsonl'))-done):
        for path in paths:
            rows=[]
            for line in path.read_text().splitlines():
                row=json.loads(line)
                req=SLMRequest.model_validate(row['request'])
                prepared=prepare_rag_input(req,rag)
                if prepared.request is None:
                    raise ValueError('A member review has no explicit Layer 2 source selection')
                request=prepared.request.model_dump(exclude_unset=True)
                rows.append(dict(case_id=row['case_id'],request=request))
            tmp=(args.out/path.name).with_suffix('.tmp')
            tmp.write_text(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in rows))
            tmp.replace(args.out/path.name)
            done.add(path)
            count += len(rows)
            if len(done)%10==0: print(f'{count} requests prepared',flush=True)
    print('cached unique queries',db.execute('select count(*) from results where config=?',(fingerprint(args.index,args.config),)).fetchone()[0])
    db.close()

if __name__=='__main__':
    main()
