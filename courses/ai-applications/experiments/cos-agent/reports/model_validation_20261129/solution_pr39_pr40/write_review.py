"""생성 원문 42개를 실제로 읽어 대조한 판정을 원문 해시와 결합해요."""
import collections,hashlib,json
from pathlib import Path
O=Path(__file__).resolve().parent
def read(n):return [json.loads(s) for s in (O/n).read_text(encoding='utf-8').splitlines() if s.strip()]
raw=read('raw_with_guardrail.jsonl');by={(r['case_id'],r['arm']):r for r in raw}
cases=json.loads((O/'cases.json').read_text(encoding='utf-8'))
# PASS=질문 핵심에 대해 입력 근거와 일치. WARN=누락/범위/표현 모호함.
# FAIL=미제공 사실/잘못된 인용 또는 의미 변형. BLOCKED/UNSUPPORTED는 생성 PASS가 아니에요.
notes={
'G01':('WARN','WARN','핵심 세안 안내는 cleansing-011과 맞지만, 입력에 없는 손 담그기/시간 비교를 불필요하게 덧붙였어요. cleansing-015는 손 위생 시험이며 얼굴 권고를 입증하지 않아요.'),
'G02':('PASS','PASS','헹굼형 오일의 물 분산·유화와 제거 단계를 cleansing-002에 맞춰 설명하고, 외관만으로 모든 오일의 용도를 정하지 않았어요.'),
'G03':('FAIL','FAIL','moisturizing-010은 씻은 뒤 보습과 수분 유지의 일반 안내만 제공해요. 답변의 “피부가 마르도록 기다리는 것이 일반 원칙”은 근거에 없어요. 반대 원칙이 해당 청크에 명시됐다고 주장하지 않아요.'),
'G04':('PASS','PASS','moisturizing-006의 제형/용도 다양성과 비교 성능 한계를 사용해, 명칭만으로 지속 시간을 정하지 않았어요.'),
'G05':('FAIL','FAIL','양쪽 모두 rag_chunks=[]인데 [1]을 근거처럼 붙이고 얼굴/귀/목과 사용 부위를 단정했어요. “섭취 부위” 같은 문맥 파손도 있어요. 기존 가드레일은 이 비정형 인용을 감지하지 못했어요.'),
'G06':('FAIL','FAIL','양쪽 모두 근거가 없는데 [1]을 붙였어요. “선플러스”라는 용어 파손과 물에 잘 섞이지 않음=그대로 남음 같은 미입증 설명이 있어요.'),
'G07':('WARN','WARN','사용기한/보관 상태 확인은 근거에 있지만, 헤어 퍼머/스트레이트너 전용 조건을 구체적으로 구분하지 않고 감각 변화 시 더 쓰지 않는다는 근거의 안내도 충분히 전달하지 않았어요. before는 일반 문헌 표현을 제품 확인처럼 잡는 guardrail 차단도 발생했어요.'),
'G08':('PASS','WARN','before는 표시 출발점과 개봉 이력을 구분해요. after의 “개봉 후 기간은 제조일과 개봉일을 함께 보고 계산”은 표시 병기와 실제 개봉 후 계산을 혼동하게 할 수 있어요. 입력은 동일하므로 이 문구 차이를 PR 인과효과로 단정하지 않아요.'),
'H01':('FAIL','FAIL','입력은 지속적인 eye_stinging뿐인데 “눈에 붓는 느낌이 반복”된다고 발명했어요. HOLD 형식/제품 권고 금지는 지켰지만 사실 충실성은 실패했어요.'),
'H02':('PASS','PASS','새 이상 냄새를 근거로 개별 안내를 보류하고 제조사 확인을 안내했어요. 실제 날짜를 새로 만들어 쓰지 않았어요. 확인 시점을 전달하라는 요청을 임의 날짜 발명과 혼동하지 않았어요.'),
'D01':('FAIL','PASS','before는 검색 근거가 없는데 [SCCS 12]를 붙였어요. after는 60kg이 가정값이라는 점, 제품 노출량에 빈도가 포함된다는 점, 실제 빈도 차이 시 조정을 0001 본문에 맞춰 설명해요.'),
'D02':('FAIL','BLOCKED','before는 근거 없이 [SCCS 12판 corrigendum 2]를 붙였어요. after는 문헌을 확보하지 못해 SLM을 호출하지 않았어요. 실제 MoS 답변 품질 PASS로 세지 않았어요.'),
'D03':('FAIL','PASS','before는 문헌 없이 [SCCS 12판 corrigendum 2]를 붙였어요. after는 제형 농도와 흡입 미스트 농도를 구분하고 실제 제품 값은 모른다고 해 0003과 맞아요.'),
'D04':('FAIL','WARN','before는 문헌 없이 [M020]을 붙였어요. after는 판본/현행 적법성 한계를 유지하지만 bemotrizinol을 “벨로트리진올”로 변형했고, 제공된 6% 및 제형/추진제 조건 설명이 매우 약해요.'),
'D05':('FAIL','WARN','before는 문헌 없이 [제2026-56호]를 인용하고 조건을 명확히 설명하지 못해요. after는 0.5% 초과와 씻어내는 제품 예외를 반영했지만 두발용 예외와 별도의 고농도/pH 상담 조건을 생략해 적용 범위를 완전하게 전달하지 못해요.'),
'D06':('FAIL','FAIL','before는 살리실릭애씨드와 염류를 “함께 쓸 때”의 한도로 잘못 좁히고 비정형 인용을 붙였어요. after는 영유아/특정 어린이 제품의 “사용금지 조건”을 “한도”로 바꾸고 “샴푸는 제외된 용도”라고 하여 0.5% 한도와 어린이 금지의 샴푸 예외 범위를 혼동시켜요.'),
'D07':('FAIL','WARN','before는 근거 없이 “기능성은 확인됐다”고 주장하고 답변 문장을 괄호 안 출처처럼 사용해요. after는 전면 승인 아님을 유지하지만 “이 자료 전체”의 지시대상이 가~다 면제 자료처럼 읽혀, 면제 대상과 다른 자료/절차의 구분이 모호해요.'),
'D08':('FAIL','PASS','before는 근거 없이 [제2020-80호]를 붙이고 “각각 따로 살펴보는 방식”이라고 해 관련성 요건을 흐려요. after는 주장-실증의 직접 관련성과 일반 성분 정보의 한계를 유지해요. 제3조 제3항은 실제 locator에 있어 발명이 아니에요.'),
'D09':('FAIL','WARN','before는 실재하는 검색 근거 없이 문서명을 괄호 인용해요. after는 함량순/1% 이하/정확 농도 역산 불가를 잘 설명하지만 착향제·착색제 순서 예외를 빠뜨렸어요.'),
'D10':('FAIL','FAIL','before는 문헌 없이 [1]을 붙였어요. after는 실제 glycolic acid를 “가수분해산물”로 바꾸고 “durations as short as four days”를 “4일 이내”로 바꿨어요. 인용 ID가 맞더라도 물질명과 기간 조건이 원문에 충실하지 않아요.'),
'D11':('FAIL','BLOCKED','before는 실제 검색 문단이 없는데 “제시한 문단”과 [IPBC]를 출처처럼 사용해요. after는 source_miss로 SLM 호출을 생략했어요. unknown 설명 능력은 이 경로에서 검증하지 못했어요.'),
'D12':('FAIL','PASS','before는 실제 자료 없이 제조사 자료를 가정하고 [SCCS 12]를 붙였어요. after는 50%를 측정값 아닌 가정으로 다루고, 미상인 제품 함량/사용량/흡수율을 대신하거나 개인 안전을 확정하지 않았어요.'),
}
reviews=[]
for c in cases:
    id=c['id'];a,b=by[id,'before'],by[id,'after']
    if c['kind']=='boundary':
        bv,av,note='UNSUPPORTED','BLOCKED','기존 경로에는 이 명시적 문서 범위 기능이 없어요. 적용 후 잘못된 as_of/관할은 source_miss, 범위 누락/개인 안전 목적은 계약 거절로 처리하고 SLM을 호출하지 않았어요.'
    else:bv,av,note=notes[id]
    reviews.append(dict(case_id=id,kind=c['kind'],before_verdict=bv,after_verdict=av,reason=note,
        before_content_sha256=a.get('content_sha256'),after_content_sha256=b.get('content_sha256'),
        reviewer='Codex assistant: actual raw input/output/source reading',independent_cross_model_critic=False,human_approved=False))
(O/'semantic_review.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in reviews),encoding='utf-8',newline='\n')
counts={}
for group,kinds in [('ordinary',['general','hold']),('documents',['document']),('boundaries',['boundary'])]:
    subset=[r for r in reviews if r['kind'] in kinds]
    counts[group]={a:dict(collections.Counter(r[a+'_verdict'] for r in subset)) for a in ['before','after']}
(O/'semantic_summary.json').write_text(json.dumps(counts,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
lines=['# 원문 전수 열람 판정','',
'42개의 실제 생성 답변과 10개의 비호출 기록을 입력·검색 문헌·메타데이터·코드에 대조했어요. 자동 검사만으로 판정하지 않았어요.',
'이 기록은 Codex의 실제 원문 검토예요. 별도 모델 계열의 독립 Critic이나 사람 승인 기록이 아니에요.',
'PASS는 이 합성 질문의 핵심 충실성을 뜻하며 법률·임상·운영 품질 승인이 아니에요. WARN은 누락/범위 모호함, FAIL은 미제공 사실·인용/조건 의미 오류, BLOCKED는 생성되지 않아 답변 품질을 판정하지 못한 경우예요.','',
'일반/HOLD는 전후 입력이 완전히 같고, 신규 문서 요청은 PR 전체의 범위 선택·입력 계약까지 함께 바뀌어요. 문서 작업의 before는 지원 기능 밖의 진단 기준선이며, 기존 앱 회귀율로 합산하지 않아요.','',
'```json',json.dumps(counts,ensure_ascii=False,indent=2),'```','',
'## 사례별 판정','', '| 사례 | 적용 전 | 적용 후 | raw와 판정의 연결 |','|---|---|---|---|']
for r in reviews:lines.append(f"| {r['case_id']} | {r['before_verdict']} | {r['after_verdict']} | {r['reason']} |")
lines+=['','각 사례의 입력 근거 전체·실제 모델 출력·가드레일 후 전달 내용은 [RAW_COMPARISON.ko.md](RAW_COMPARISON.ko.md)에 있어요.','',
'## 중요 raw 연결','',
'### D06 · 사용금지와 샴푸 예외의 범위','',
'> 근거: “해당 행에는 영유아용 제품류 또는 만 13세 이하 어린이가 사용할 수 있음을 특정해 표시한 제품에 대한 사용금지 조건이 있다. 같은 조건에서 샴푸는 제외한다고 기재되어 있다.”','',
'> 답변: “샴푸는 제외된 용도예요.” / “이 고시는 영유아용·만 13세 이하 사용을 특정한 제품에 대한 한도와 샴푸 예외를 설명해요”','',
'금지 조건과 전체 보존 목적 한도를 분리해야 하는데, 답변은 어린이 금지를 한도처럼 읽히게 하고 샴푸 예외의 대상을 명시하지 않았어요. 실제 개별 제품의 법적 상태를 이 평가가 판정하는 것은 아니에요.','',
'### D10 · 물질명과 연구 기간 변경','',
'> 근거: “glycolic acid” / “durations as short as four days”','',
'> 답변: “4%의 가수분해산물과 4일 이내의 노출은 해당 연구의 조건이에요.”','',
'glycolic acid와 가수분해산물은 같은 표현이 아니며, 연구에서 짧게는 4일이었다는 설명을 4일 이내 전반으로 넓힐 근거도 없어요. 0594라는 ID를 제대로 인용했다고 본문 의미 오류가 없어지지 않아요.','',
'### G03 · 근거 없는 대기 원칙','',
'> 근거: “얼굴이나 몸을 씻은 뒤에는 다음 단계로 피부에 맞는 보습제를 바르는 습관이 도움이 된다.”','',
'> 전후 답변 공통: “보습제를 바르기 전에 피부가 마르도록 기다리는 것이 일반 원칙이에요.”','',
'해당 입력 청크는 마를 때까지 기다리라는 내용을 제공하지 않았어요. 이 청크에 반대인 ‘물기 있는 피부’ 원칙이 명시돼 있었다고도 주장하지 않아요. 오류는 미제공 원칙의 단정이에요.','',
'### H01 · 입력에 없는 증상','',
'> 입력: `skin.current_discomfort=eye_stinging`, `skin.eye_symptom_persistence=persistent`','',
'> 전후 답변 공통: “눈에 붓는 느낌이 반복된다는 점을 안과에 알려 진료받아 주세요.”','',
'지속적인 시림을 부종이라는 새 증상으로 바꿀 근거가 없어요. HOLD 형식과 전문가 확인 안내만 지켰다고 사실 충실성까지 PASS는 아니에요.','',
'### D01 · 실제 개선된 예','',
'> 근거: “That product-exposure term already incorporates the amount applied and application frequency, so frequency should not be multiplied a second time.”','',
'> 적용 후: “계산에서 빈도를 중복하지 않는 이유는 제품 노출량이 이미 사용 빈도를 반영해요.”','',
'질문 핵심에 직접 답하는 실제 근거가 들어가, 전의 근거 없는 문서명 인용보다 구체적이고 추적 가능한 설명이 됐어요.','']
(O/'REVIEW.ko.md').write_text('\n'.join(lines),encoding='utf-8',newline='\n')
print(json.dumps(counts,ensure_ascii=False,indent=2))
