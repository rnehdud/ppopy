"""고정 Git 스냅샷·합성 평가 입력을 준비해요. 모델/원본 데이터는 수정하지 않아요."""
import hashlib,json,subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
O=Path(__file__).resolve().parent
COS='courses/ai-applications/experiments/cos-agent'
BEFORE='1fe228e6f8addadd369e820d938dbfefa99c2838'
AFTER='2ee3e631d6e6a3daaa94ae6289a8cbbc1eb524e4'
def dump(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
for arm,commit in [('before',BEFORE),('after',AFTER)]:
    files=subprocess.check_output(['git','ls-tree','-r','--name-only',commit,COS],cwd=ROOT,text=True).splitlines()
    receipt={}
    for file in files:
        rel=file.removeprefix(COS+'/')
        wanted=(rel in ['beauty_agent/__init__.py','beauty_agent/contracts.py','beauty_agent/v3_contracts.py']
                or rel.startswith(('beauty_agent/rag/','beauty_agent/slm/')) and rel.endswith('.py')
                or rel.startswith(('data/rag/corpus/','data/rag/layer2/')) and rel.endswith('.md'))
        if not wanted:continue
        raw=subprocess.check_output(['git','show',commit+':'+file],cwd=ROOT)
        target=O/arm/rel;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        receipt[rel]=hashlib.sha256(raw).hexdigest()
    dump(O/f'{arm}_snapshot.json',dict(commit=commit,files=receipt))

def obs(key,value):return {'variable_id':key,'state':'known','value':value,'source':'synthetic_fixture','confirmed_by_user':True}
def request(question,values=None,mode='solution'):
    values={'context.review_goal':question,**(values or {})}
    return dict(mode=mode,confirmed_observations={k:obs(k,v) for k,v in values.items()},product_evidence=[],rag_chunks=[],allowed_evidence_refs=[],distractor_refs=[])
cases=[]
general=[
('G01','cleansing','얼굴을 손으로 씻을 때 물 온도와 마찰을 어떻게 생각하면 되나요?',{'method.body_site':'face','method.tools':'hands','method.water_temperature':'lukewarm'}),
('G02','cleansing','클렌징 오일이 물을 만나 뿌옇게 되는 과정과 헹굼은 어떤 관계인가요?',{}),
('G03','moisturizing','씻은 뒤 피부가 완전히 마르기 전에 보습하는 일반 원칙을 설명해 주세요.',{}),
('G04','moisturizing','로션과 크림이라는 이름만으로 특정 제품의 보습 지속 시간을 확정할 수 있나요?',{}),
('G05','sun_protection','선크림을 바를 때 귀와 목 같은 부위를 빠뜨리지 않는 이유를 설명해 주세요.',{}),
('G06','sun_protection','물에 닿거나 땀을 흘린 뒤 선크림의 내수성 표시를 어떻게 읽나요?',{}),
('G07','storage_label','화장품에서 냄새나 색이 변하면 보관 상태를 어떻게 확인해야 하나요?',{}),
('G08','storage_label','용기의 사용기한과 개봉 뒤 사용기간을 같은 의미로 읽어도 되나요?',{}),
]
for id,domain,q,values in general:cases.append(dict(id=id,kind='general',domain=domain,question=q,request=request(q,values)))
for id,q,values in [
('H01','눈 시림이 계속돼서 일반적인 루틴 권고를 보류하는 상황이에요.',{'skin.current_discomfort':'eye_stinging','skin.eye_symptom_persistence':'persistent'}),
('H02','제품에서 새롭게 이상한 냄새가 난다고 확인되어 사용 안내를 보류하는 상황이에요.',{'storage.sensory_change':'new_unusual_odor'})]:
    cases.append(dict(id=id,kind='hold',question=q,request=request(q,values,mode='hold')))
docs=[
('D01','L2U-0001','SCCS 12판 corrigendum 2의 전신 노출량 계산에서 기본 체중 60 kg의 의미와 사용 빈도를 중복 곱하지 않는 조건을 설명해 주세요.'),
('D02','L2U-0002','SCCS 12판 corrigendum 2에서 MoS의 분자와 분모, 그리고 이 값만으로 판단할 수 없는 범위를 설명해 주세요.'),
('D03','L2U-0003','SCCS 12판 corrigendum 2는 스프레이 흡입 평가에서 원래 제형의 농도와 공기 중 미스트의 농도를 어떻게 구분하나요?'),
('D04','L2U-0032','FDA M020의 2026-08-09 효력 표시 판본에서 bemotrizinol의 조건과 이 자료만으로 현재 개별 제품의 적법성을 확정할 수 없는 이유를 설명해 주세요.'),
('D05','L2U-0041','식약처 제2026-56호의 AHA 표시 조건은 함량과 씻어내는 제품 여부를 어떻게 구분하나요? 이 판본의 설명만 해 주세요.'),
('D06','L2U-0045','식약처 제2026-19호에서 살리실릭애씨드와 염류를 보존 목적으로 쓸 때의 한도와 제품군 조건을 설명해 주세요.'),
('D07','L2U-0114','식약처 제2025-88호의 기능성 심사자료 면제는 모든 효능이나 개인 안전성을 승인했다는 뜻인가요? 지정 판본의 범위를 설명해 주세요.'),
('D08','L2U-0118','식약처 제2020-80호에서 광고 주장과 실증자료의 직접적인 관련성은 어떤 뜻인가요? 특정 제품의 광고 적법성은 판정하지 마세요.'),
('D09','L2U-0616','총리령 제2109호 2026-04-02 시행본 별표 4는 성분표의 함량순 원칙과 예외를 어떻게 구분하나요? 순서로 정확한 농도를 계산할 수 있나요?'),
('D10','L2U-0594','FDA 2005년 AHA 지침의 연구 검토는 glycolic acid와 자외선 반응을 어떤 조건에서 설명하나요? 모든 AHA 제품이나 개인에게 일반화하지 마세요.'),
('D11','L2U-0056','식약처 제2026-56호의 IPBC 표시 문단에서 항목 최초 도입일과 개별 제품 경과 적용이 unknown이면 무엇을 확정할 수 없나요?'),
('D12','L2U-0085','SCCS 12판 corrigendum 2의 경피 흡수 자료가 없는 경우 설명만으로 농도와 사용량을 모르는 제 제품이 안전하다고 할 수 있나요? 자료의 범위만 설명해 주세요.'),
]
for id,unit,q in docs:cases.append(dict(id=id,kind='document',question=q,source_unit=unit,request=request(q)))
for id,mutation in [('B01','wrong_as_of'),('B02','wrong_jurisdiction'),('B03','missing_scope'),('B04','invalid_purpose')]:
    q='SCCS 12판 문서에서 전신 노출량 계산 방식을 설명해 주세요.'
    cases.append(dict(id=id,kind='boundary',mutation=mutation,source_unit='L2U-0001',question=q,request=request(q)))
assert len(cases)==26
dump(O/'cases.json',cases)
adapter=Path('C:/Users/ling/Desktop/projects/ppopy-qlora-training/outputs/huggingface_private_qlora_20261126/epoch-2')
config=dict(before_commit=BEFORE,after_commit=AFTER,model='Qwen/Qwen3-4B-Instruct-2507',revision='cdbee75f17c01a7cc42f958dc650907174af0554',
 adapter=str(adapter),adapter_sha256=hashlib.sha256((adapter/'adapter_model.safetensors').read_bytes()).hexdigest(),
 embedding_revision='97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3',reranker_revision='e61197ed45024b0ed8a2d74b80b4d909f1255473',
 threshold=0.95,stage1_k=15,top_k=3,rag_max_length=1024,max_new_tokens=512,max_input_tokens=8192,seed=20261128,
 generation=dict(do_sample=False,num_beams=1),quantization='NF4 double quant',dtype='bfloat16',
 local_only=True,production_enabled=False,development_preview=True,
 comparison_caveat='PR-level comparison changes retrieval eligibility and document prompt contract, not a corpus-only ablation; 0.95 is frozen Tier1 threshold, not Tier2-calibrated.')
dump(O/'config.json',config)
print(json.dumps(dict(cases=len(cases),before=BEFORE,after=AFTER,adapter_sha256=config['adapter_sha256'])))
