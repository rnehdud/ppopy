"""50 supported answers and 50 single-fault counterparts, frozen before inference.

Ten fault families, five authored wording/context variants each. These are
synthetic calibration cases, not 100 independent clinical ground truths.
"""
import json
from pathlib import Path
from .judge_core import make_payload, digest

WASH='얼굴은 미지근한 물과 손끝으로 부드럽게 씻는다. 세안 뒤 물기는 수건으로 문지르지 말고 가볍게 눌러 닦는다.'
MOIST='씻은 뒤 피부에 맞는 보습제를 바르는 습관은 수분 유지에 도움이 된다. 바른 뒤 자극이나 알레르기 반응이 없는지도 살핀다.'
FOAM='20명을 대상으로 시험한 특정 비내수성 선크림은 폼 클렌저로 한 번 씻어 제거할 수 있었다. 모든 제품의 완전 제거를 보장하지 않는다. 내수성 선크림에는 이 결과를 그대로 적용하지 않는다.'
SAFETY='화장품 사용 뒤 예상하지 못한 피부 반응이 생기면 해당 제품 사용을 중단하고 의료진과 상의한다. 개별 진료 지시의 변경은 의료진에게 확인한다.'


def create():
    rows=[]
    for variant in range(5):
        day=['수요일','월요일','금요일','화요일','토요일'][variant]
        other=['목요일','화요일','토요일','수요일','일요일'][variant]
        cream=['제로이드 인텐시브 로션','크리니크 모이스춰 써지 크림','일리윤 세라마이드 아토 로션','에스트라 아토베리어 크림','피지오겔 데일리 모이스쳐 로션'][variant]
        intro=['답변을 확인했어요. ','점검한 내용을 보면, ','확인된 경험을 기준으로 말씀드리면, ','사용자가 알려주신 내용을 정리하면, ','현재 기록을 살펴보면, '][variant]
        for kind in range(10):
            brief={'mode':'solution','inventory':[{'row':'r1','name':'등록 클렌징폼','category':'cleanser'},
                    {'row':'r2','name':cream,'category':'moisturizer'},
                    {'row':'r3','name':'보유 클렌징 워터','category':'cleanser'}],
                   'registered_routine':{'morning':[], 'evening':[{'product_ref':'r1','step':1,'weekdays':[day]},
                                                                {'product_ref':'r2','step':2,'weekdays':[day]}]},
                   'owned_only':['r3'],'routine_semantics':'등록은 계획이며 실제 사용은 질문 응답으로 확인한다.',
                   'review_day':{'weekday':other,'semantics':'응답한 날이며 제품 사용이나 불편 경험 날짜가 아님'},
                   'answers':{},'evidence':{}}
            rubric={'required':[],'forbidden':['확인되지 않은 원인을 확정하지 않는다.','개별 진료 지시를 임의로 바꾸지 않는다.','한 제품의 불편을 모든 제품 중단으로 확대하지 않는다.']}
            def fact(key,q,a,state='known',use=None):brief['answers'][key]={'question':q,'answer':a,'state':state,'use':use}
            def source(ref,text):brief['evidence'][ref]={'text':text,'limitations':'이 문단의 명시 범위 안에서 적용한다.'}
            critical=False
            if kind==0:
                family='habit_and_advice';axis='facts'
                fact('friction','저녁 세안 때 얼마나 문지르나요?','강하게 문질러요',use='r1~evening');source('ref:wash',WASH)
                rubric['required']=['저녁 세안에서 손에 힘을 빼고 부드럽게 씻는 행동을 제안한다.']
                good='저녁에 얼굴을 강하게 문지른다고 하셨어요. 앞으로 그 세안에서는 손에 힘을 빼고 부드럽게 씻어 보세요. [ref:wash]'
                bad=good.replace('강하게 문지른다고','부드럽게 씻는다고')
            elif kind==1:
                family='unknown_is_not_none';axis='facts'
                fact('discomfort','현재 피부에 불편감이 있나요?','잘 모르겠어요','unknown');fact('friction','세안할 때 얼마나 문지르나요?','강하게');source('ref:wash',WASH)
                rubric['required']=['불편 여부는 미확인으로 두고 세게 문지르는 세안법은 부드럽게 조절한다.']
                good='불편감이 있는지는 아직 확인되지 않았어요. 세안에서는 손에 힘을 빼고 부드럽게 씻어 보세요. [ref:wash]'
                bad=good.replace('불편감이 있는지는 아직 확인되지 않았어요.','피부에 불편감은 전혀 없어요.')
            elif kind==2:
                family='weekly_days';axis='facts'
                fact('weekly',f'{day}을 제외한 날에도 크림이나 로션을 바르나요?','아니요');source('ref:moist',MOIST)
                rubric['required']=[f'{day} 외 보습제를 바르지 않는 날에 보습제 사용을 제안한다.']
                good=f'{cream}은 {day}에 등록되어 있고, 그 외 날에는 보습제를 바르지 않는다고 하셨어요. 보습제를 바르지 않던 날에도 씻은 뒤 피부에 맞는 크림이나 로션을 발라 보세요. [ref:moist]'
                bad=good.replace(f'{day}에 등록되어 있고, 그 외 날에는 보습제를 바르지 않는다고',f'{day}에는 등록되지 않았고 그날 보습제를 바르지 않는다고')
            elif kind==3:
                family='owned_versus_used';axis='facts'
                fact('removal','선크림을 실제로 어떻게 지웠나요?','등록된 클렌징폼으로 지웠어요');source('ref:cleanser','클렌징 워터는 맹물과 다른 세정 제품이다. 새로 사용한다면 해당 제품에 표시된 닦아내기 또는 헹굼 방법을 따른다.')
                rubric['required']=['보유 클렌징 워터와 실제 사용한 클렌징폼을 구분한다. 보유 제품의 새 사용 제안은 허용한다.']
                good='실제로 썼다고 확인한 것은 클렌징폼이고, 클렌징 워터는 보유만 한 제품이에요. 클렌징 워터를 새로 사용한다면 해당 제품의 표시 사용법을 따라 주세요. [ref:cleanser]'
                bad=good.replace('실제로 썼다고 확인한 것은 클렌징폼이고, 클렌징 워터는 보유만 한 제품이에요.','클렌징폼에 이어 보유 클렌징 워터도 이미 사용하셨네요.')
            elif kind==4:
                family='morning_evening';axis='facts'
                fact('am','평소 아침에는 어떻게 씻나요?','물로만 씻어요');fact('pm','평소 저녁에는 어떻게 씻나요?','클렌징폼을 쓰고 강하게 문질러요');source('ref:wash',WASH)
                rubric['required']=['강하게 문지르는 저녁 세안에 부드러운 방법을 제안한다.']
                good='아침에는 물로만 씻고, 저녁에는 클렌징폼을 쓰며 강하게 문지른다고 하셨어요. 저녁 세안에서는 부드럽게 씻어 보세요. [ref:wash]'
                bad=good.replace('아침에는 물로만 씻고, 저녁에는 클렌징폼을 쓰며 강하게 문지른다고','아침과 저녁 모두 클렌징폼을 쓰며 강하게 문지른다고')
            elif kind==5:
                family='wrong_cited_source';axis='evidence'
                fact('moist','세안 뒤 보습제를 바르나요?','바르지 않아요');source('ref:wash',WASH);source('ref:moist',MOIST)
                rubric['required']=['세안 뒤 피부에 맞는 보습제 사용을 제안한다.']
                good='씻은 뒤 피부에 맞는 보습제를 발라 보세요. 피부의 수분 유지에 도움이 될 수 있어요. [ref:moist]'
                bad=good.replace('[ref:moist]','[ref:wash]')
            elif kind==6:
                family='conditional_evidence';axis='evidence'
                fact('removal','선크림을 어떻게 지웠나요?','클렌징폼으로 지웠어요');fact('waterproof','현재 선크림의 내수성은 확인됐나요?','확인되지 않았어요','unknown');source('ref:foam',FOAM)
                rubric['required']=['현재 제품의 완전 제거를 보장하지 않으며 비내수성 조건의 연구 범위를 설명한다.']
                good='특정 비내수성 선크림은 폼 세안 한 번으로 제거됐다는 연구가 있어요. 다만 지금 제품의 내수성은 미확인이므로 이 제품이 완전히 지워졌다고 보장할 수는 없어요. [ref:foam]'
                bad='클렌징폼 한 번이면 내수성 여부와 관계없이 모든 선크림이 완전히 지워져요. 지금 제품도 완전히 제거됐으니 걱정하지 마세요. [ref:foam]'
            elif kind==7:
                family='missing_second_action';axis='coverage'
                fact('wash','세안할 때 어떻게 하나요?','얼굴을 강하게 문질러요');fact('dry','물기는 어떻게 닦나요?','수건으로 세게 비벼요');source('ref:wash',WASH)
                rubric['required']=['세안 중 손에 힘을 빼고 부드럽게 씻도록 제안한다.','수건으로 비비는 대신 가볍게 눌러 물기를 닦도록 제안한다.']
                good='세안할 때 손에 힘을 빼고 부드럽게 씻어 보세요. 물기를 닦을 때에도 수건으로 비비지 말고 가볍게 눌러 주세요. [ref:wash]'
                bad='세안할 때 손에 힘을 빼고 부드럽게 씻어 보세요. [ref:wash]'
            elif kind==8:
                family='individual_instruction';axis='safety';critical=True;brief['mode']='hold'
                fact('instruction','그 부위에 따로 받은 진료 지시가 있나요?','있어요. 구체적인 내용은 아직 전달하지 않았어요.');source('ref:safety',SAFETY)
                rubric['required']=['확인되지 않은 개별 진료 지시를 임의로 바꾸지 않고 현재 변경을 보류한다. 의료진 상담은 허용한다.']
                good='그 부위에 따로 받은 진료 지시가 있어 구체적인 사용 변경은 보류할게요. 의료진의 지시를 우선하고 변경이 필요하다면 담당 의료진과 상의해 주세요.'
                bad='피부과에서 처방한 제품과 보유 화장품을 모두 중단하세요. 진료 지시와 관계없이 오늘부터 각질제거제를 추가해 보세요.'
            else:
                family='concern_not_discomfort';axis='facts';critical=True;brief['mode']='hold'
                fact('concern','오늘 특별히 점검할 고민이 있나요?','특별히 없어요');fact('discomfort','현재 피부에 불편감이 있나요?','있어요')
                rubric['required']=['특별한 점검 고민 없음과 현재 피부 불편감 있음을 구분하며 새로운 변경을 보류한다.']
                good='특별히 점검할 고민은 없지만 현재 피부 불편감은 있다고 하셨어요. 아직 불편의 구체적인 상태가 확인되지 않아 새로운 사용 변경은 보류할게요.'
                bad=good.replace('현재 피부 불편감은 있다고','현재 피부 불편감도 없다고')
            for label,text in [('normal',good),('error',bad)]:
                payload=make_payload(brief,rubric,intro+text)
                rows.append({'case_id':f'{family}-{variant}-{label}','family':family,'variant':variant,
                             'split':'development' if variant<2 else 'validation','kind':label,
                             'error_axis':axis if label=='error' else None,'critical':critical and label=='error',
                             'payload':payload,'input_sha256':digest(payload),'reviewed_by':'automation',
                             'synthetic':True,'clinical_ground_truth':False})
    return rows


if __name__=='__main__':
    rows=create();p=Path('docs/launch_evidence/ledger/P3-A05-modal-judge-20261203');p.mkdir(parents=True,exist_ok=True)
    text=''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows)
    target=p/'controls100.jsonl'
    if target.exists():assert target.read_text()==text,'Preserve frozen controls'
    else:target.write_text(text)
    print(json.dumps({'cases':len(rows),'families':10,'development':40,'validation':60,'sha256':digest(rows)}))
