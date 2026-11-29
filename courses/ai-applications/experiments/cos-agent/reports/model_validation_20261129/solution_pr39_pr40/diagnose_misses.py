"""임계값을 바꾸지 않고, 미발견 4건의 실제 모델 점수를 별도로 남겨요."""
import hashlib,json,os,sys
from pathlib import Path
os.environ.update(USE_TF='0',USE_FLAX='0',HF_HUB_OFFLINE='1',TOKENIZERS_PARALLELISM='false')
O=Path(__file__).resolve().parent;sys.path.insert(0,str(O/'after'))
from beauty_agent.rag.corpus import load_corpus_entries
from beauty_agent.rag.retriever import TwoStageReferenceRetriever
from beauty_agent.rag.qwen import QwenReranker
from beauty_agent.rag.selection import Layer2Selection
from beauty_agent.rag.query_builder import build_query
from beauty_agent.v3_contracts import SLMRequest
import torch
torch.set_num_threads(4)
cfg=json.loads((O/'config.json').read_text(encoding='utf-8'));cache=json.loads((O/'embedding_cache.json').read_text(encoding='utf-8'))
class FixedEmbedder:
    signature=cache['signature']
    def encode(self,texts,*,is_query=False):
        return [cache['vectors'][hashlib.sha256(json.dumps([is_query,t],ensure_ascii=False).encode()).hexdigest()] for t in texts]
QwenReranker.model_name=str(Path.home()/'.cache/huggingface/hub/models--Qwen--Qwen3-Reranker-0.6B/snapshots'/cfg['reranker_revision'])
ranker=QwenReranker(device='cuda:0',dtype='float16',batch_size=2,max_length=1024,revision=cfg['reranker_revision'],local_files_only=True)
data=O/'after/data/rag';entries=load_corpus_entries(data/'corpus',additional_corpus_dirs=[data/'layer2/corpus'])
rag=TwoStageReferenceRetriever(entries,FixedEmbedder(),ranker,threshold=cfg['threshold'],stage1_k=15,use_faiss=True)
byunit={e.chunk.layer2.unit_id:e.chunk.layer2 for e in entries if e.chunk.layer2}
rows=[]
for c in json.loads((O/'cases.json').read_text(encoding='utf-8')):
    if c['id'] not in ['G05','G06','D02','D11']:continue
    scoped=rag;req=SLMRequest.model_validate(c['request'])
    query=build_query(req.confirmed_observations,req.product_evidence)
    if c['kind']=='document':
        m=byunit[c['source_unit']];scoped=rag.for_sources([Layer2Selection(**{k:getattr(m,k) for k in ['source_id','jurisdiction','document_version','as_of']},purpose='source_explanation_only')]);query=c['question']
    trace=scoped.score_candidates(query)
    scores=sorted([dict(evidence_ref=s.evidence_ref,dense_score=s.dense_score,rerank_score=s.rerank_score) for s in trace.candidates],key=lambda x:-x['rerank_score'])
    result=dict(case_id=c['id'],query=query,threshold=cfg['threshold'],scores=scores,
                selected=scoped.select(trace,top_k=cfg['top_k']).model_dump(mode='json'),
                diagnostic_only=True,no_threshold_adjustment=True)
    rows.append(result);print(json.dumps(result,ensure_ascii=False),flush=True)
(O/'retrieval_miss_diagnostics.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
