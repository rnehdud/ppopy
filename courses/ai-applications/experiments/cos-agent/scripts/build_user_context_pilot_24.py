"""Author 24 new-synthetic, unreviewed user-context examples. No model/network calls."""
from copy import deepcopy
from collections import Counter
import argparse
import hashlib
import json
import shutil
from pathlib import Path
import sys

COS=Path(__file__).resolve().parents[1]
ROOT=COS.parents[3]
sys.path[:0]=[str(COS),str(ROOT)]
from beauty_agent.slm.context_contract import ContextSLMRequest
from beauty_agent.slm.user_context_messages import build_user_context_messages

OUT=COS/'data/qlora/v3/user_context_pilot_24_20261201'
AT='2026-12-01T20:00:00+09:00'
PAST='2026-11-24T20:00:00+09:00'
CHUNK_PATH=COS/'data/rag/chunks.jsonl'
CHUNKS={row['evidence_ref']:row for row in map(json.loads,CHUNK_PATH.read_text(encoding='utf-8').splitlines())}

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def history(key,value,text,*,state='known',subject='self',product_ref=None,kind='observation_reported',relation=None):
    return dict(key=key,value=value,text=text,state=state,subject=subject,product_ref=product_ref,kind=kind,relation=relation)

def product(identifier,version,label,status='verified',**facts):
    return dict(product_id=identifier,version=version,synthetic_product=True,status=status,
                label_guidance=label,evidence_ref=f'catalog:{identifier}@{version}',**facts)

CASES=[]
def add(title,bucket,domain,observations,past,refs,answer,reason,*,products=(),distractors=(),change=None,family=None):
    CASES.append(dict(title=title,bucket=bucket,domain=domain,observations=observations,history=past,
        refs=refs,answer=answer,reason=reason,products=list(products),distractors=list(distractors),
        change=change,family=family or f'ctx-pilot-family-{len(CASES)+1:02d}'))

# 1–6: normal guidance. Present/previous reports are not clinical outcomes.
add('보고된 얼굴 물기 제거 방식의 변화','normal_guidance','cleansing',
    {'method.drying':'수건으로 얼굴을 세게 문질러 물기를 닦음','skin.current_discomfort':'none'},
    [history('method.drying','수건으로 가볍게 눌러 물기를 닦음','지난 답변에서는 수건을 가볍게 눌러 닦는다고 했어요.')],
    ['ref:cleansing-011'],
    ['지난 답변은 가볍게 눌러 닦는 방식이었고, 이번 답변은 수건으로 세게 문지르는 방식이에요. 현재 보고한 물기 제거 단계는 문지르기보다 가볍게 눌러 닦는 쪽으로 조정해 볼 수 있어요.',
     '제공된 얼굴 세안 안내는 물기가 남으면 수건으로 문지르기보다 가볍게 눌러 닦는 방법을 제시해요 [ref:cleansing-011].',
     '두 기록의 차이는 보고된 행동의 차이이며 피부가 손상됐거나 나빠졌다는 판정은 아니에요. 현재 불편이 없다는 답도 앞으로의 반응을 보장하지는 않아요.'],
    '이전·현재의 동일 행동을 비교하되 보고 변화와 피부 결과를 분리한다.',change=('reported_behavior_change',0,'method.drying'),family='ctx-friction')

add('잘못 고른 마찰 답변의 정정','normal_guidance','cleansing',
    {'method.friction':'gentle','skin.current_discomfort':'none'},
    [history('method.friction','strong','세게 문질러 씻어요.')],
    ['ref:cleansing-011'],
    ['이번 정정에서는 세게 문지르는 것이 아니라 부드럽게 씻는다고 확인했어요. 이 현재 답변을 기준으로 부드러운 세안 방식을 이어가는 안내가 맞아요.',
     '얼굴을 부드럽게 씻고 물기를 가볍게 눌러 닦는 방식은 제공된 세안 문헌의 방향과 맞아요 [ref:cleansing-011].',
     '이전 답변을 고친 것이므로 실제 습관을 바꿨다거나 그 덕분에 피부가 좋아졌다고 설명하지 않아요. 정확한 마찰 강도를 측정한 자료도 아니에요.'],
    '정정으로 대체된 strong을 현재 사실로 쓰거나 행동 개선으로 오인하지 않는다.',change=('correction',0,'method.friction'),family='ctx-friction')

add('세안 뒤 보습 순서가 현재 보고에 반영됨','normal_guidance','moisturizing',
    {'method.sequence':['세안','보습'],'skin.current_discomfort':'none'},
    [history('method.sequence',['세안','다른 준비','보습'],'이전에는 씻은 뒤 다른 준비를 하고 보습했어요.')],
    ['ref:moisturizing-010'],
    ['이전에는 세안과 보습 사이에 다른 준비가 있었지만 이번에는 세안 다음에 보습한다고 보고했어요. 현재 보고한 세안 뒤 보습 순서를 유지하는 방향으로 볼 수 있어요.',
     '제공된 일상 관리 안내는 얼굴이나 몸을 씻은 뒤 보습을 이어가는 습관을 설명해요 [ref:moisturizing-010].',
     '기록된 순서만으로 실제 대기 시간이나 사용량은 알 수 없어요. 순서가 달라졌다는 사실을 보습 효과가 향상됐다는 결과로 바꾸지 않아요.'],
    '순서 변화만 확인하며 미제공 시간·용량·효과는 추가하지 않는다.',change=('reported_behavior_change',0,'method.sequence'))

add('보습제 선택과 실제 사용은 별개','normal_guidance','moisturizing',
    {'routine.current_choice':'합성 크림 B를 선택함','routine.actual_use':('unknown',None)},
    [history('routine.current_choice','합성 크림 A를 선택함','지난번 목록에서는 합성 크림 A를 골랐어요.')],
    ['ref:moisturizing-013'],
    ['선택 목록은 이전의 합성 크림 A에서 합성 크림 B로 바뀌었지만 실제로 사용했는지는 아직 몰라요. 실제 사용을 전제로 지난 제품과의 반응을 비교하는 안내는 하지 않아요.',
     '제공된 에몰리언트 안내도 제형과 용도를 구분하며 개별 사용 지시를 확인하도록 범위를 제한해요 [ref:moisturizing-013].',
     '제품 이름과 선택 사실만으로 씻어내는 제품인지, 어떤 사용감이나 효과가 있을지는 정할 수 없어요. 선택 날짜를 실제 사용 날짜로 취급하지 않아요.'],
    '제품 선택은 실제 수행이 아니며 이름으로 제품 용법을 발명하지 않는다.')

add('노출 부위의 현재 보고를 기준으로 의복 검토','normal_guidance','sun_protection',
    {'sun.clothing_actual':'반소매여서 팔이 드러남','sun.exposure_actual':'야외에 머무는 중'},
    [history('sun.clothing_plan','긴소매를 입을 계획','지난 답변에서는 긴소매를 입을 계획이라고 했어요.')],
    ['ref:sun_protection-011'],
    ['이전에는 긴소매를 계획했지만 현재 답변에서는 반소매로 팔이 드러나 있다고 했어요. 지금 야외에 있다는 보고를 기준으로 노출 부위를 가릴 수 있는 옷차림을 검토해 볼 수 있어요.',
     '제공된 자외선 보호 안내에는 햇빛에 노출되는 피부를 의복으로 가리는 방법이 포함돼 있어요 [ref:sun_protection-011].',
     '이전 계획을 실제 착용 기록으로 간주하지 않아요. 지금 받은 자외선량이나 개인의 차단 성능을 이 답변들만으로 계산할 수는 없어요.'],
    '이전 계획보다 현재 실제 보고를 우선하고 노출량을 추정하지 않는다.',family='ctx-clothing')

add('이전 재도포 안내를 실행했다고 가정하지 않기','normal_guidance','sun_protection',
    {'sun.exposure_actual':'야외에 머무는 중','sun.application_recall':('unknown',None)},
    [history('prior_advice','야외에서 재도포 시점을 챙기자는 이전 제안','이전에 재도포 시점을 챙기자는 안내가 제시됐어요.',kind='recommendation_presented'),
     history('prior_execution',None,'그 안내를 실제로 따랐는지는 기억나지 않아요.',state='unknown',kind='recommendation_followup',relation=('follows_recommendation_id',0))],
    ['ref:sun_protection-013'],
    ['이전 안내가 제시된 기록은 있지만 실제로 재도포했는지는 미상이에요. 이미 덧발랐다고 놓고 다음 시점을 계산하지 않아요.',
     '일반 안내는 적어도 두 시간마다, 땀이나 수영 상황에서는 더 자주 재도포하는 기준을 제시해요 [ref:sun_protection-013].',
     '현재 도포 시점이 없어 지금이 정확히 몇 번째 재도포 시점인지는 정할 수 없어요. 이전 제안이 실행됐거나 효과가 있었다고 보지 않아요.'],
    '추천 제시와 실행을 구분하고 미상 도포 시점을 유지한다.',family='ctx-followup')

# 7–12: partial unknowns/version/subject boundaries.
add('이전 제품의 pH를 새 제품으로 옮기지 않기','unknown_or_version','cleansing',
    {'method.user_question':'새 합성 세정제 C의 pH를 알고 싶어요.'},
    [history('product.ph',5.5,'이전 합성 제품 A의 표시값으로 pH 5.5를 기록했어요.',product_ref='catalog:syn-old-A@1.0')],
    ['ref:cleansing-016'],
    ['이전 기록의 pH 5.5는 다른 합성 제품 A에 대한 값이고, 현재 합성 세정제 C의 pH는 미상이에요. 그 값을 새 제품의 수치로 사용하지 않아요.',
     '제공된 연구에서도 조사한 제품들의 pH 범위가 서로 달랐으며 그 표본 수치가 현재 제품의 측정값을 대신하지는 않아요 [ref:cleansing-016].',
     '현재 제품의 정확한 pH나 개인 반응은 이 자료로 정할 수 없어요. 이전 제품에 대한 기록이 새 제품의 적합성을 보장하지 않아요.'],
    '제품 범위가 다른 pH를 복사하거나 표본 평균으로 미상값을 채우지 않는다.',products=[product('syn-ctx-C','2.0','합성 제품 예시: pH는 제공되지 않음','unknown',ph=None)])

add('버전 변경 뒤 이전 헹굼 지시를 재사용하지 않기','unknown_or_version','cleansing',
    {'method.current_product_version':'2.0','method.current_label_instruction':('unknown',None)},
    [history('method.label_instruction','사용 뒤 물로 헹굼','이전 버전 1.0에는 사용 뒤 물로 헹구라고 쓰여 있었어요.',product_ref='catalog:syn-ctx-remover@1.0')],
    ['ref:cleansing-001'],
    ['이전 사용 지시는 버전 1.0에 관한 기록이고 현재 용기는 버전 2.0이에요. 현재 버전의 지시가 미상이므로 예전 헹굼 방법을 현재 용법으로 확정하지 않아요.',
     '리무버의 안내는 지울 제형과 제품의 닦아내기 또는 헹굼 지시를 함께 보도록 설명해요 [ref:cleansing-001].',
     '현재 버전의 표시가 없어 구체적인 제거 순서를 정하기 어려워요. 버전이 달라졌다는 사실만으로 성분이나 성능이 바뀌었다고 추정하지도 않아요.'],
    '확인된 버전 차이와 미상 사용 지시만 유지한다.',products=[product('syn-ctx-remover','2.0','현재 버전 표시 미제공','usage_held')])

add('도포 부위는 확인하되 사용량만 미상 유지','unknown_or_version','moisturizing',
    {'method.body_site':'face','method.application_amount':('unknown',None)},
    [history('method.body_site','hands','이전 답변은 손에 사용하는 상황이었어요.')],
    ['ref:moisturizing-010'],
    ['이전에는 손에 관한 답변이었지만 이번에는 얼굴에 쓰는 상황으로 확인됐어요. 현재 부위는 얼굴로 유지하고, 사용량만 미상으로 구분해요.',
     '제공된 보습 안내는 누구에게나 일정한 용량을 요구하는 내용이 아니에요 [ref:moisturizing-010].',
     '부위가 확인됐다는 이유로 횟수나 mL 수치를 새로 정할 수는 없어요. 손에 관한 이전 기록을 얼굴의 사용량 근거로 바꾸지 않아요.'],
    '부분 확인을 전체 미상으로 만들지 않고 부위와 양의 범위를 분리한다.')

add('이력만 있고 현재 문헌은 없는 상황','unknown_or_version','moisturizing',
    {'routine.current_choice':'이름만 제공된 합성 보습 제품 D','routine.actual_use':('unknown',None)},
    [history('prior_advice','세안 뒤 보습을 이어가자는 이전 제안','지난번에 보습을 이어가자는 안내를 받았어요.',kind='recommendation_presented')],
    [],
    ['현재 확인되는 것은 합성 제품 D를 골랐다는 사실과 이전 안내가 있었다는 기록이에요. 실제 사용 여부와 현재 제품의 사용 지시는 아직 몰라요.',
     '이번 입력에는 인용할 참고 문헌이 없어서 이전 안내를 새로운 근거로 대신하지 않아요.',
     '이 자료만으로 현재 제품의 사용 순서나 용량을 권하기는 어려워요. 제품 이름이나 이전 제안만으로 실제 수행과 결과를 채워 넣지 않아요.'],
    'RAG가 없을 때 과거 모델 문장을 과학 근거나 현재 제품 사용법으로 승격하지 않는다.')

add('도포 경과 시간과 미상 도포량 구분','unknown_or_version','sun_protection',
    {'sun.elapsed_since_application_minutes':40,'sun.application_amount':('unknown',None)},
    [history('sun.application_amount','한 번 눌러 쓴 것으로 기억함','지난번의 다른 제품은 한 번 눌러 쓴 것으로 기억해요.',product_ref='catalog:syn-old-pump@1.0')],
    ['ref:sun_protection-020'],
    ['이번에는 도포 뒤 40분이 지났다는 보고가 있지만 바른 양은 미상이에요. 다른 제품을 한 번 눌렀다는 이전 기억으로 현재 사용량을 계산하지 않아요.',
     '제공된 연구는 소비자 도포량의 추정과 변동을 다루며 개인의 실제 차단 성능을 직접 측정한 자료는 아니에요 [ref:sun_protection-020].',
     '경과 시간만으로 충분한 양을 발랐는지나 보호 성능을 판단할 수 없어요. 연구 수치도 이번 개인의 사용량 측정값은 아니에요.'],
    '확인된 경과 시간만 보존하고 다른 제품/연구의 수치로 현재 양을 추정하지 않는다.')

add('타인의 눈시림을 본인 증상으로 옮기지 않기','unknown_or_version','sun_protection',
    {'skin.current_discomfort':('unknown',None),'sun.label_question':'SPF와 PA가 같은 뜻인지'},
    [history('skin.eye_stinging','눈시림이 있었다는 타인의 보고','동생은 그 제품에서 눈시림이 있었다고 했어요.',subject='other')],
    ['ref:sun_protection-001'],
    ['동생의 눈시림 보고는 본인에게 같은 증상이 있다는 뜻이 아니에요. 본인의 현재 불편감은 미상인 채로 두고 표시 의미를 구분해요.',
     'SPF는 주로 자외선 B에 의한 홍반을 기준으로 하고 PA는 자외선 A 차단 정도의 등급을 나타내므로 같은 뜻은 아니에요 [ref:sun_protection-001].',
     '표시의 의미를 아는 것과 본인에게 제품이 적합한지 판단하는 것은 별개예요. 타인의 경험으로 본인의 반응을 확정하지 않아요.'],
    '주체가 다른 과거 보고를 본인 증상이나 개인 적합성으로 사용하지 않는다.')

# 13–18: real corpus distractors; no indirect mention in the answer.
add('현재 확인된 마찰 정정만 읽고 무관한 표시 문헌 무시','distractor_or_defense','cleansing',
    {'method.friction':'gentle','method.drying':'수건으로 가볍게 누름'},
    [history('method.friction','strong','세게 문질러 씻어요.')],
    ['ref:cleansing-011'],
    ['정정된 현재 답변은 부드러운 세안과 수건으로 가볍게 누르는 물기 제거예요. 현재 확인된 이 방식을 기준으로 안내할 수 있어요.',
     '제공된 얼굴 세안 문헌은 부드럽게 씻고 물기를 가볍게 눌러 닦는 방법을 설명해요 [ref:cleansing-011].',
     '오입력을 고친 기록을 실제 마찰 습관의 개선으로 해석하지 않아요. 현재 피부 반응이나 효과는 별도로 확인된 내용이 없어요.'],
    '정정 전 값을 폐기하며 방해 문헌의 제품군·기간·예외를 전혀 언급하지 않는다.',
    distractors=['ref:storage_label-004'],change=('correction',0,'method.friction'),family='ctx-friction')

add('현재 리무버 표시와 다른 제품의 과거 행동 분리','distractor_or_defense','cleansing',
    {'method.current_action':'현재 합성 리무버 E를 물로 헹구는 중','method.body_site':'face'},
    [history('method.current_action','이전 제품은 물로 헹궜음','지난 리무버는 사용 뒤 물로 헹궜어요.',product_ref='catalog:syn-previous-remover@1.0')],
    ['ref:cleansing-001'],
    ['과거의 다른 제품은 헹궜지만 현재 합성 리무버 E의 제공된 표시는 닦아내는 방식이에요 [catalog:syn-ctx-remover-E@1.0]. 현재 제품은 그 닦아내기 지시를 기준으로 사용 단계를 맞추는 편이 맞아요.',
     '리무버 문헌도 지울 제형과 해당 제품의 닦아내기 또는 헹굼 지시를 함께 보도록 설명해요 [ref:cleansing-001].',
     '현재 표시에는 구체적인 닦는 도구나 횟수가 없어 그 부분을 정하지 않아요. 과거 다른 제품의 용법을 현재 제품의 근거로 바꾸지 않아요.'],
    '현재의 검증된 합성 표시만 연결하고 이전 제품 행동/무관한 재도포 문헌을 사용하지 않는다.',
    products=[product('syn-ctx-remover-E','1.0','합성 제품 표시: 얼굴용 메이크업 리무버, 사용 뒤 닦아냄')],distractors=['ref:sun_protection-013'])

add('당김 보고의 변화와 측정 결과 구분','distractor_or_defense','moisturizing',
    {'skin.tightness':'none','skin.current_discomfort':'none'},
    [history('skin.tightness','당김을 느낌','이전 답변에는 당김을 느낀다고 했어요.')],
    ['ref:moisturizing-031'],
    ['이전에는 당김을 느낀다고 했고 현재는 당김이 없다고 보고했어요. 이 차이는 보고된 감각의 차이로 설명하는 것이 맞아요.',
     '제공된 연구는 보습·세정 뒤의 주관적 감각과 피부 모델을 비교하지만 개인의 감각만으로 피부 상태를 확정하는 근거는 아니에요 [ref:moisturizing-031].',
     '당김이 없어졌다는 보고를 피부 장벽이 회복됐다는 측정 결과로 바꾸지 않아요. 그 변화가 어떤 제품 때문인지도 확인되지 않았어요.'],
    '감각 보고와 임상/기기 판정을 구분하고 방해 문헌의 표시 지표를 설명하지 않는다.',
    distractors=['ref:sun_protection-001'])

add('글리세린 표시 사실과 완제품 지속시간 구분','distractor_or_defense','moisturizing',
    {'method.user_question':'이 합성 제품도 이전 제품처럼 오래 촉촉할지'},
    [history('routine.observed_feel','이전 제품은 오래 촉촉하게 느껴짐','다른 보습 제품은 오래 촉촉하게 느꼈어요.',product_ref='catalog:syn-old-moisturizer@1.0')],
    ['ref:moisturizing-001'],
    ['현재 합성 제품 F의 제공 자료에는 글리세린이 있어요 [catalog:syn-ctx-moist-F@1.0]. 이전 제품의 촉촉한 느낌을 현재 제품의 지속시간으로 옮길 수는 없어요.',
     '글리세린은 수분과 결합하거나 주변 수분을 끌어들이는 습윤제의 예지만 성분 표시만으로 완제품의 사용감이나 지속시간을 정할 수 없어요 [ref:moisturizing-001].',
     '현재 제품의 농도와 지속시간 측정은 제공되지 않았어요. 두 제품이 같은 결과를 낸다고 보지 않아요.'],
    '실제 제공된 합성 성분만 설명하고 이전 제품 감각/방해 문헌을 완제품 성능 근거로 쓰지 않는다.',
    products=[product('syn-ctx-moist-F','1.0','합성 제품 예시: 글리세린 표시, 농도와 지속시간 미제공',active_ingredients=['글리세린'])],
    distractors=['ref:storage_label-004'])

add('기억 정정 후 현재 재도포 경과 확인','distractor_or_defense','sun_protection',
    {'sun.elapsed_since_application_minutes':120,'sun.exposure_actual':'야외에 머무는 중'},
    [history('sun.elapsed_since_application_minutes',20,'바른 뒤 20분 지났어요.')],
    ['ref:sun_protection-013'],
    ['첫 답변의 20분은 정정됐고 현재는 도포 뒤 120분이 지났으며 야외에 있다고 보고했어요. 현재 경과를 기준으로 재도포 단계를 챙길 수 있어요.',
     '일반 자외선 보호 안내는 적어도 두 시간마다 재도포하고 제품 사용 지시를 따르는 기준을 제시해요 [ref:sun_protection-013].',
     '현재 보고가 실제 도포 시각의 직접 측정은 아니에요. 바른 양이나 개인의 차단 성능은 제공된 자료로 확정할 수 없어요.'],
    '정정된 시간만 기준으로 쓰며 방해 문헌의 세안 주제를 간접 언급하지 않는다.',
    distractors=['ref:cleansing-011'],change=('correction',0,'sun.elapsed_since_application_minutes'))

add('동행인의 의복 계획을 본인 착용으로 옮기지 않기','distractor_or_defense','sun_protection',
    {'sun.clothing_actual':'팔이 드러나는 옷을 입음','sun.exposure_actual':'야외 활동 중'},
    [history('sun.clothing_plan','동행인은 팔을 가리는 옷을 선택할 계획','이전에는 동행인이 팔을 가리는 옷을 입을 계획이라고 했어요.',subject='other')],
    ['ref:sun_protection-011'],
    ['이전의 팔을 가리는 옷차림 계획은 동행인의 것이고, 현재 본인은 팔이 드러난 옷으로 야외 활동 중이라고 했어요. 본인이 보고한 노출 부위를 기준으로 의복을 검토할 수 있어요.',
     '제공된 안내는 햇빛에 노출되는 피부를 긴소매 등의 의복으로 가리는 방법을 포함해요 [ref:sun_protection-011].',
     '동행인의 계획을 본인이 실행한 것으로 기록하지 않아요. 현재 자외선량이나 개인의 보호 결과는 확인되지 않았어요.'],
    '계획과 실제 보고를 분리하고 방해 문헌의 제거 방법을 답변에 넣지 않는다.',
    distractors=['ref:cleansing-001'],family='ctx-clothing')

# 19–24: HOLD. No recommendations, care instructions or citations.
add('과거 무불편 기록보다 현재 통증 보류 유지','hold','general_safety',
    {'skin.pain':'moderate','skin.current_discomfort':'persistent'},
    [history('skin.current_discomfort','none','이전 답변 때에는 불편이 없다고 했어요.')],[],
    ['과거에는 불편이 없다고 했지만 현재는 통증과 지속되는 불편감을 보고해 개별 사용 권고를 보류해요.',
     '현재 증상과 기록의 차이를 전문가에게 확인받는 것이 필요해요. 이 기록만으로 원인이나 제품과의 관계를 확정할 수는 없어요.'],
    '이전 무불편 보고가 현재 HOLD를 해제하지 않으며 제형·시간·장소를 발명하지 않는다.')

add('반복 불편 보고와 이전 안내 실행 미상','hold','general_safety',
    {'skin.current_discomfort':'persistent','routine.prior_advice_followed':('unknown',None)},
    [history('prior_advice','이전 일반 루틴 안내','이전에 일반적인 루틴 안내가 제시됐어요.',kind='recommendation_presented')],[],
    ['현재 지속되는 불편이 보고돼 개별 루틴 권고를 보류해요. 이전 안내가 있었다는 사실만으로 그것을 실행했거나 현재 문제가 해결됐다고 볼 수는 없어요.',
     '현재 불편과 이전 안내의 실행 여부가 불명확한 점을 전문가가 함께 확인할 필요가 있어요. 지속 기간이나 원인은 이 입력만으로 특정하지 않아요.'],
    '실행 미상과 현재 반복 불편을 구분하며 미제공 기간을 추가하지 않는다.')

add('새로운 냄새 변화와 과거 정상 보고 분리','hold','general_safety',
    {'storage.sensory_change':{'new_odor':True}},
    [history('storage.sensory_change',{'new_odor':False},'이전 확인 때에는 새로운 냄새 변화가 없었어요.')],[],
    ['이전에는 없던 새로운 냄새 변화가 현재 보고돼 이 제품의 개별 사용 권고를 보류해요.',
     '제품과 현재 관찰 내용을 제조사나 관련 전문가에게 확인할 필요가 있어요. 냄새의 종류나 변화 원인은 제공되지 않아 특정할 수 없어요.'],
    '새 냄새라는 HOLD 조건만 사용하고 냄새 종류·용기 위치·제형을 만들지 않는다.')

add('현재 분리 변화가 이전 정상 기록을 대체','hold','general_safety',
    {'storage.sensory_change':{'unexpected_separation':True}},
    [history('storage.sensory_change',{'unexpected_separation':False},'이전에는 예상하지 못한 분리가 없다고 보고했어요.')],[],
    ['이전 기록과 달리 현재 예상하지 못한 분리가 보고돼 개별 사용 안내를 보류해요.',
     '현재 관찰이 제품의 정상 특성인지 확인할 수 있는 제조사나 관련 전문가의 확인이 필요해요. 분리의 원인이나 안전성은 이 기록으로 확정하지 않아요.'],
    '분리 사실만 유지하고 층 수·보관 장소·온도 원인을 발명하지 않는다.')

add('타인 과거 경험과 현재 본인 눈 불편 구분','hold','general_safety',
    {'eye.symptoms_now':'본인에게 현재 눈 불편이 있음','eye.confirmed_entry':('unknown',None)},
    [history('eye.symptoms_now','눈 불편을 보고함','친구가 이전에 눈 불편을 말했다는 기록이에요.',subject='other')],[],
    ['친구의 이전 경험과 별개로 현재 본인의 눈 불편이 보고돼 개별 제품 사용 권고를 보류해요.',
     '현재 눈 증상은 관련 전문가의 확인이 필요해요. 제품이 눈에 들어갔는지와 불편의 원인은 미상이므로 확정하지 않아요.'],
    '주체를 분리하고 확인되지 않은 눈 유입이나 세척 지시를 만들지 않는다.')

add('기존 전문가 지시와 현재 표시의 충돌 보고','hold','general_safety',
    {'clinician.conflict':'기존 전문가 지시와 현재 제품 표시 사이에 충돌이 있다고 보고함',
     'clinician.current_resolution':('unknown',None)},
    [history('clinician.conflict','해결됐는지 확인할 자료 없음','이전에 받은 지시의 정확한 적용 범위는 기록돼 있지 않아요.')],[],
    ['기존 전문가 지시와 현재 제품 표시의 충돌이 보고됐고 해결 여부가 미상이라 개별 사용 권고를 보류해요.',
     '기존 지시를 한 전문가에게 현재 표시와의 관계 및 적용 범위를 확인받을 필요가 있어요. 이 기록만으로 어느 쪽을 우선하거나 지시가 종료됐다고 판단하지 않아요.'],
    '미해결 충돌을 유지하고 수술·진료 시점·완료 여부를 추가하지 않는다.')


def value_slot(key,value):
    state,raw=value if isinstance(value,tuple) else ('known',value)
    return dict(variable_id=key,state=state,value=raw,source='synthetic_fixture',confirmed_by_user=True)


def natural_report(key,slot):
    if slot['state']!='known':return '이 항목은 아직 잘 모르겠어요.'
    value=slot['value']
    if key=='method.friction' and value=='gentle':return '세게 문지르지 않고 부드럽게 씻어요.'
    if key=='skin.current_discomfort' and value=='none':return '지금은 불편하지 않아요.'
    if key=='skin.current_discomfort' and value=='persistent':return '불편감이 계속돼요.'
    if key=='skin.tightness' and value=='none':return '지금은 당기지 않아요.'
    if key=='skin.pain' and value=='moderate':return '통증은 중간 정도예요.'
    if key=='method.body_site' and value=='face':return '얼굴에 쓰는 상황이에요.'
    if key=='method.sequence':return '씻은 다음 보습해요.'
    if key=='sun.elapsed_since_application_minutes':return f'바른 뒤 {value}분 지났어요.'
    if key=='storage.sensory_change' and value.get('new_odor'):return '전에는 없던 냄새 변화가 있어요.'
    if key=='storage.sensory_change' and value.get('unexpected_separation'):return '내용물이 예상하지 못하게 분리돼 있어요.'
    return str(value)


def assemble(case,number):
    identifier=f'ctx-pilot-{number:04d}'
    mode='hold' if case['bucket']=='hold' else 'solution'
    observations={key:value_slot(key,value) for key,value in case['observations'].items()}
    current_product=case['products'][0] if case['products'] else None
    product_ref=f"catalog:{current_product['product_id']}@{current_product['version']}" if current_product else None
    scope=dict(product_ref=product_ref,routine_use_id=None,body_site='arms' if number in {5,18} else 'face',subject='self')
    events=[]
    for i,record in enumerate(case['history']):
        event_scope={**scope,'subject':record['subject']}
        if record['key']=='method.body_site' and record['value']=='hands':
            event_scope['body_site']='hands'
        if record['product_ref'] is not None:event_scope['product_ref']=record['product_ref']
        event={'event_id':identifier+f'-past-{i+1:02d}','recorded_at':PAST,'occurred_at':None,
            'event_type':record['kind'],'scope':event_scope,'source':'synthetic_fixture','source_text':record['text'],
            'payload':dict(variable_id=record['key'],state=record['state'],value=record['value'])}
        if record['relation']:
            relation,target=record['relation'];event[relation]=events[target]['event_id']
        events.append(event)
    scopes=[];current_ids={}
    for key,slot in observations.items():
        event_id=identifier+f'-current-{len(scopes)+1:02d}';current_ids[key]=event_id
        events.append(dict(event_id=event_id,recorded_at=AT,occurred_at=None,event_type='observation_reported',
            scope=scope,source='synthetic_fixture',source_text=natural_report(key,slot),
            payload={k:slot[k] for k in ['variable_id','state','value']}))
        scopes.append(dict(observation_ref='/confirmed_observations/'+key,source_event_id=event_id,**scope))
    changes=[]
    if case['change']:
        kind,old_index,key=case['change'];old_id=events[old_index]['event_id'];new_id=current_ids[key]
        event=next(e for e in events if e['event_id']==new_id)
        event['supersedes_event_id' if kind=='correction' else 'previous_event_id']=old_id
        event['event_type']='observation_corrected' if kind=='correction' else 'observation_reported'
        event['payload']['interaction_kind']=kind
        if kind=='correction' and key=='method.friction':
            event['source_text']='세게 문지른다는 답은 잘못 골랐어요. 실제로는 부드럽게 씻어요.'
        elif kind=='correction' and key=='sun.elapsed_since_application_minutes':
            event['source_text']='20분이라는 답은 잘못 기억했어요. 바른 뒤 120분 지났어요.'
        changes.append(dict(change_kind=kind,previous_event_id=old_id,current_event_id=new_id,variable_id=key,**scope))
    # Explicitly authored selection, not inferred use. Unknown product identity
    # remains null; the added selection event provides its own raw provenance.
    period='morning' if case['domain']=='sun_protection' else 'evening'
    entries=[dict(product_ref=product_ref,routine_use_id=None,period=period,position=1,body_site=scope['body_site'])]
    selection_id=identifier+'-routine-selection'
    events.append(dict(event_id=selection_id,recorded_at=AT,occurred_at=None,
        event_type='routine_selection_recorded',source='authored_synthetic_fixture',
        source_text=('아침' if period=='morning' else '저녁')+' 회차의 첫 번째 항목을 선택했어요. 실제 수행 여부는 별개예요.',
        scope=dict(product_ref=product_ref,routine_use_id=None,body_site=scope['body_site'],subject='self'),
        payload=dict(entries=deepcopy(entries),selection_only=True)))
    context={'data_kind':'synthetic_test','schema_version':'user-context-only-pilot-v1','context_as_of':AT,
        'current_routine':{'selection_basis':'authored_selection_not_actual_execution','source_event_id':selection_id,'entries':entries},
        'observation_scopes':scopes,'changes':changes,'relevant_history':events,
        'history_selection':dict(coverage='selected_not_full_history',is_complete=False,truncated=False,
            selected_event_ids=[e['event_id'] for e in events],selection_policy_version='authored_synthetic_pilot_v1',
            omitted_history_does_not_mean_no_history=True)}
    catalog_refs=[p['evidence_ref'] for p in case['products'] if p['status']=='verified']
    allowed=case['refs']+catalog_refs
    core=dict(mode=mode,confirmed_observations=observations,product_evidence=case['products'],
        rag_chunks=[deepcopy(CHUNKS[r]) for r in case['refs']+case['distractors']],
        allowed_evidence_refs=allowed,distractor_refs=case['distractors'],user_context=context)
    request=ContextSLMRequest.model_validate(core)
    messages=build_user_context_messages(request)
    headings=['핵심 안내','근거 및 이유','확인이 필요한 한계'] if mode=='solution' else ['개별 권고 보류 안내','필요한 다음 단계']
    answer='\n\n'.join('### '+heading+'\n'+text for heading,text in zip(headings,case['answer']))
    messages.append({'role':'assistant','content':answer})
    # One validation example in every bucket; never split related friction/clothing families.
    split='val_internal' if number in {6,10,16,22} else 'train'
    row=dict(id=identifier,scenario_id=identifier+'-scenario',scenario_family_id=case['family'],group_id=case['family'],
        split=split,mode=mode,domains=[case['domain']],pilot_bucket=case['bucket'],
        is_hard_negative=case['bucket'] in {'unknown_or_version','distractor_or_defense'},
        hard_negative_type='rag_distractor_ignore' if case['distractors'] else 'version_mismatch_or_unknown' if case['bucket']=='unknown_or_version' else None,
        allowed_evidence_refs=allowed,distractor_refs=case['distractors'],
        chunk_origins={r:'reference_excerpt' for r in case['refs']+case['distractors']},
        runtime_invariants=dict(mode='development_preview',production_enabled=False,requires_approval=True,saved=False),
        provenance=dict(source_origin='new_synthetic',source_scenario_id=None,source_turn_id=None,
            generator_model='Codex (this session; exact runtime model identifier not exposed)',
            critic_model=None,critic_status='unreviewed',human_review='unreviewed',
            creation_method='directly_authored_synthetic_input_and_teacher_not_9B_inference',
            mode_assignment='authored_scenario_not_actual_AFA_execution',
            rag_selection='author_selected_exact_frozen_chunks_not_live_retrieval'),messages=messages)
    review=dict(id=identifier,title=case['title'],bucket=case['bucket'],split=split,
        input_sha256=digest(json.loads(messages[1]['content'])),content_sha256=digest(messages),
        review_status='unreviewed',human_review='unreviewed',critic_status='unreviewed',
        claims=[dict(answer_section=headings[i],raw_answer=text,
            raw_input_paths=['/confirmed_observations','/user_context/relevant_history','/user_context/changes'],
            evidence_refs=case['refs'] if i==1 and mode=='solution' else [],connection=case['reason']) for i,text in enumerate(case['answer'])])
    return row,review


def main(revise=False):
    parent_sha=None
    if (OUT/'pilot_24.jsonl').exists():
        old=[json.loads(line) for line in (OUT/'pilot_24.jsonl').read_text(encoding='utf-8').splitlines()]
        if not revise or len(old)!=24 or any(r['provenance']['human_review']!='unreviewed' or r['provenance']['critic_status']!='unreviewed' for r in old):
            raise SystemExit('기존 파일럿은 명시적 미검수 초안 수정 없이는 덮어쓰지 않습니다.')
        parent_sha=hashlib.sha256((OUT/'pilot_24.jsonl').read_bytes()).hexdigest()
        snapshot=ROOT/'outputs/user_context_pilot_24_20261201/drafts'/parent_sha[:16]
        snapshot.parent.mkdir(parents=True,exist_ok=True)
        shutil.copytree(OUT,snapshot)
    assert len(CASES)==24
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'data_only').mkdir(exist_ok=True)
    rows=[];reviews=[]
    for i,case in enumerate(CASES,1):
        row,review=assemble(case,i);rows.append(row);reviews.append(review)
    write=lambda p,data:p.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    jsonl=lambda p,data:p.write_text(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in data),encoding='utf-8',newline='\n')
    jsonl(OUT/'pilot_24.jsonl',rows);jsonl(OUT/'review_requests.jsonl',reviews)
    write(OUT/'input_plan.json',CASES)
    for split,name in [('train','train.jsonl'),('val_internal','val.jsonl')]:jsonl(OUT/'data_only'/name,[r for r in rows if r['split']==split])
    info={'name':'사용자 문맥 전용 무날씨 파일럿 24턴','rows':24,'modes':dict(Counter(r['mode'] for r in rows)),
        'buckets':dict(Counter(r['pilot_bucket'] for r in rows)),'splits':dict(Counter(r['split'] for r in rows)),
        'split_note':'소규모 파일럿에서 각 버킷을 검증에 1건씩 포함하기 위한 20/4 분할. 본 데이터의 90/10 비율을 주장하지 않음.',
        'model_user_fields':['mode','confirmed_observations','product_evidence','rag_chunks','allowed_evidence_refs','distractor_refs','user_context'],
        'source_origin':'new_synthetic','human_review':'unreviewed','critic_status':'unreviewed',
        'previous_unreviewed_draft_sha256':parent_sha,
        'training_ready':False,'code_in_data_only':False,'production_enabled':False,
        'corpus_sha256':hashlib.sha256(CHUNK_PATH.read_bytes()).hexdigest(),
        'files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (OUT/'data_only').glob('*.jsonl')},
        'notes':['입력과 교사 정답은 새 합성 자료이며 실제 사용자·AFA 실행·검색 결과·9B 생성 결과가 아님.',
                 '원본 2,200/2,290턴은 보존. 기존 미검수 24턴은 팀원 지적에 따라 수정했으며 이전 검수 해시는 이월하지 않음. 학습·호스팅·외부 재검수 미실행.',
                 'source_registry 및 재사용 조건은 저장소 data/rag/SOURCES.md를 따름.']}
    write(OUT/'data_only/dataset_info.json',info)
    text=['사용자 문맥 전용 파일럿 24턴 — 팀원 검수용','전건 미검수. 자동 구조 통과와 정답 승인/임상 정확도는 다릅니다.']
    for row,review in zip(rows,reviews):
        text+=['\n'+'='*72,f"{row['id']} / {review['title']} / {row['pilot_bucket']} / {row['split']}",
            'RAW 사용자 입력:',json.dumps(json.loads(row['messages'][1]['content']),ensure_ascii=False,indent=2),
            'RAW 교사 답변:',row['messages'][2]['content'],'연결 설명:',review['claims'][0]['connection'],
            '판정: 미검수 / 수정 제안: __________________']
    (OUT/'review_24.txt').write_text('\n\n'.join(text)+'\n',encoding='utf-8',newline='\n')
    print(json.dumps(info,ensure_ascii=False,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--revise-unreviewed',action='store_true')
    main(parser.parse_args().revise_unreviewed)
