"""실제 Qwen 임베딩/리랭킹 + FAISS로 고정 입력을 검색해 SLM 메시지를 저장해요."""
import argparse,gc,hashlib,json,os,sys,time,traceback
from pathlib import Path
os.environ.update(USE_TF='0',USE_FLAX='0',HF_HUB_OFFLINE='1',TOKENIZERS_PARALLELISM='false')
O=Path(__file__).resolve().parent
cfg=json.loads((O/'config.json').read_text(encoding='utf-8'))
cases=json.loads((O/'cases.json').read_text(encoding='utf-8'))
def dump(name,obj):(O/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
def emit(**kw):print(json.dumps(kw,ensure_ascii=False),flush=True)
def key(text,query=False):return hashlib.sha256(json.dumps([query,text],ensure_ascii=False).encode()).hexdigest()
arg=argparse.ArgumentParser();arg.add_argument('phase',choices=['embed','before','after']);args=arg.parse_args()
sys.path.insert(0,str(O/('after' if args.phase=='embed' else args.phase)))
from beauty_agent.rag.corpus import load_corpus_entries
from beauty_agent.rag.qwen import QwenEmbedder,QwenReranker
hub=Path.home()/'.cache/huggingface/hub'
QwenEmbedder.model_name=str(hub/'models--Qwen--Qwen3-Embedding-0.6B/snapshots'/cfg['embedding_revision'])
QwenReranker.model_name=str(hub/'models--Qwen--Qwen3-Reranker-0.6B/snapshots'/cfg['reranker_revision'])
from beauty_agent.rag.query_builder import build_query
from beauty_agent.rag.retriever import TwoStageReferenceRetriever
from beauty_agent.v3_contracts import SLMRequest
from beauty_agent.slm.prompt_builder import build_messages
import torch
torch.set_num_threads(4)

if args.phase=='embed':
    data=O/'after/data/rag'
    entries=load_corpus_entries(data/'corpus',additional_corpus_dirs=[data/'layer2/corpus'])
    assert len(entries)==243
    dump('corpus_243.json',[dict(domain=e.domain,title=e.title,chunk=e.chunk.model_dump(mode='json')) for e in entries])
    docs=list(dict.fromkeys(e.embedding_text for e in entries))
    queries=[]
    for c in cases:
        req=SLMRequest.model_validate(c['request'])
        queries.extend([c['question'],build_query(req.confirmed_observations,req.product_evidence)])
    queries=list(dict.fromkeys(queries))
    embed=QwenEmbedder(device='cuda:0',dtype='float16',batch_size=2,max_length=cfg['rag_max_length'],revision=cfg['embedding_revision'],local_files_only=True)
    vectors={}
    for is_query,texts in [(False,docs),(True,queries)]:
        for offset in range(0,len(texts),8):
            batch=texts[offset:offset+8];vs=embed.encode(batch,is_query=is_query)
            for text,v in zip(batch,vs):vectors[key(text,is_query)]=v
            emit(phase='embedding',query=is_query,done=min(offset+8,len(texts)),total=len(texts))
    dump('embedding_cache.json',dict(signature=embed.signature,vectors=vectors,truncated_inputs=embed.truncated_inputs))
    emit(phase='embedding_complete',corpus=len(entries),queries=len(queries),truncated=embed.truncated_inputs)
    sys.exit(0)

cache=json.loads((O/'embedding_cache.json').read_text(encoding='utf-8'))
class FixedEmbedder:
    signature=cache['signature']
    def encode(self,texts,*,is_query=False):return [cache['vectors'][key(t,is_query)] for t in texts]
data=O/args.phase/'data/rag'
entries=load_corpus_entries(data/'corpus',**({'additional_corpus_dirs':[data/'layer2/corpus']} if args.phase=='after' else {}))
ranker=QwenReranker(device='cuda:0',dtype='float16',batch_size=2,max_length=cfg['rag_max_length'],revision=cfg['reranker_revision'],local_files_only=True)
rag=TwoStageReferenceRetriever(entries,FixedEmbedder(),ranker,threshold=cfg['threshold'],stage1_k=cfg['stage1_k'],use_faiss=True)
rag.save(O/(args.phase+'_index'))
byunit={e.chunk.layer2.unit_id:e.chunk.layer2 for e in entries if getattr(e.chunk,'layer2',None) is not None}
output=[]
for c in cases:
    started=time.perf_counter();rec=dict(case_id=c['id'],kind=c['kind'],arm=args.phase,question=c['question'])
    req=SLMRequest.model_validate(c['request'])
    try:
        if args.phase=='before' and c['kind']=='boundary':
            rec.update(status='unsupported_before_PR39_PR40',model_messages=None)
        elif args.phase=='after':
            from beauty_agent.rag.handoff import prepare_rag_input
            from beauty_agent.rag.selection import Layer2Selection
            options={}
            if c['kind'] in ['document','boundary']:
                meta=byunit[c['source_unit']]
                scope={k:getattr(meta,k) for k in ['source_id','jurisdiction','document_version','as_of']}
                scope['purpose']='source_explanation_only'
                if c.get('mutation')=='wrong_as_of':scope['as_of']='1900-01-01'
                if c.get('mutation')=='wrong_jurisdiction':scope['jurisdiction']='NONMATCHING-JURISDICTION'
                if c.get('mutation')=='invalid_purpose':scope['purpose']='personal_product_safety'
                options={'source_question':c['question'],'source_scope':[] if c.get('mutation')=='missing_scope' else [Layer2Selection(**scope)]}
                rec['requested_scope']=scope
            prepared=prepare_rag_input(req,rag,top_k=cfg['top_k'],**options)
            rec.update(retrieval=prepared.retrieval.model_dump(mode='json'),source_miss=prepared.source_miss,
                       status='source_miss' if prepared.source_miss else 'ready',model_messages=build_messages(prepared.request) if prepared.request is not None else None)
        else:
            # 문서 질문도 양쪽에 같은 검색문을 넣되, 옛 경로에는 문서 범위 기능이 없어요.
            result=rag.retrieve(c['question'],top_k=cfg['top_k']) if c['kind']=='document' else rag.retrieve_for_request(req,top_k=cfg['top_k'])
            data=req.model_dump();data['rag_chunks']=[ch.model_dump() for ch in result.chunks]
            data['allowed_evidence_refs']=[ch.evidence_ref for ch in result.chunks]
            prepared=SLMRequest.model_validate(data)
            rec.update(retrieval=result.model_dump(mode='json'),status='ready',model_messages=build_messages(prepared))
        if rec.get('model_messages'):
            raw=json.loads(rec['model_messages'][1]['content'])
            assert 'kb_judgments' not in raw
            rec['prompt_sha256']=hashlib.sha256(json.dumps(rec['model_messages'],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            if c['kind'] in ['general','hold']:assert all(not ch.get('layer2') for ch in raw['rag_chunks'])
            if args.phase=='after' and c['kind']=='document':
                assert raw['reference_question']==c['question']
                assert all(ch['layer2']['source_id']==rec['requested_scope']['source_id'] for ch in raw['rag_chunks'])
    except Exception as exc:
        rec.update(status='rejected' if c['kind']=='boundary' else 'error',model_messages=None,error_type=type(exc).__name__,error=str(exc))
    rec['retrieval_elapsed_s']=time.perf_counter()-started;output.append(rec)
    with (O/(args.phase+'_contexts.jsonl')).open('a',encoding='utf-8',newline='\n') as f:f.write(json.dumps(rec,ensure_ascii=False)+'\n')
    emit(phase='retrieval',arm=args.phase,case=c['id'],status=rec['status'],refs=[ch['evidence_ref'] for ch in rec.get('retrieval',{}).get('chunks',[])])
dump(args.phase+'_retrieval_summary.json',dict(corpus_count=len(entries),reranker_signature=ranker.signature,truncated_inputs=ranker.truncated_inputs,status_counts={s:sum(r['status']==s for r in output) for s in {r['status'] for r in output}}))
