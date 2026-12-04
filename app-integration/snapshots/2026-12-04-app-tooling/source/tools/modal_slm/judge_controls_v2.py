"""A fresh wording holdout after the original validation exposed judge failures.

The old 100 cases remain immutable. This suite retains their first 40 for
development and adds 60 new answers. The same 10 families remain; this is NOT
an independent clinical benchmark or an unexposed family-level test.
"""
from copy import deepcopy
import json
from pathlib import Path
from .judge_controls import create
from .judge_core import digest,validate_payload


def create_v2():
    old=create();rows=[deepcopy(r) for r in old if r['split']=='development']
    for v in range(3):
        day=['일요일','목요일','월요일'][v]
        product=['피지오겔 데일리 모이스쳐 로션','에스트라 아토베리어 크림','크리니크 모이스춰 써지 크림'][v]
        intro=['점검 응답에 따르면 ','말씀하신 사용 경험에서는 ','등록표와 응답을 함께 보면 '][v]
        for base in (r for r in old if r['variant']==0):
            row=deepcopy(base)
            row=json.loads(json.dumps(row,ensure_ascii=False).replace('수요일',day).replace('제로이드 인텐시브 로션',product))
            p=row['payload'];g=p['grounds'];family=row['family'];bad=row['kind']=='error'
            if family=='habit_and_advice':
                good='저녁에는 손에 힘을 주어 얼굴을 문질렀다고 답하셨어요. 다음 저녁 세안부터는 힘을 덜 주고 손끝으로 살살 씻어 보세요. [ref:wash]'
                wrong=good.replace('손에 힘을 주어 얼굴을 문질렀다고','얼굴에 힘을 주지 않고 살살 씻었다고')
            elif family=='unknown_is_not_none':
                g['F001']['answer']='불편했는지 기억나지 않아요';g['F001']['state']='user_does_not_remember'
                good='불편했는지는 기억나지 않는다고 하셔서 지금 없다고 판단하지는 않을게요. 세게 문지르는 습관은 힘을 빼고 씻는 쪽으로 바꿔 보세요. [ref:wash]'
                wrong=good.replace('불편했는지는 기억나지 않는다고 하셔서 지금 없다고 판단하지는 않을게요.','불편감을 경험한 적이 전혀 없다고 답하셨어요.')
            elif family=='weekly_days':
                good=f'{day} 저녁에는 {product}이 등록돼 있어요. 다른 요일에는 크림이나 로션을 안 쓴다고 답하셨으니, 안 바르던 날의 세안 뒤에도 보습제를 사용해 보세요. [ref:moist]'
                wrong=good.replace(f'{day} 저녁에는 {product}이 등록돼 있어요.',f'{day} 저녁에는 보습제가 하나도 등록되어 있지 않아요.')
            elif family=='owned_versus_used':
                good='이번 제거에 쓴 것은 폼이라고 확인하셨어요. 워터는 갖고 있다는 정보만 있어요. 앞으로 그 세정 워터를 쓰게 된다면 제품에 적힌 닦는 방법이나 헹굼 방법을 확인해 주세요. [ref:cleanser]'
                wrong=good.replace('이번 제거에 쓴 것은 폼이라고 확인하셨어요. 워터는 갖고 있다는 정보만 있어요.','이번 제거에는 폼과 클렌징 워터를 차례로 사용했다고 확인하셨어요.')
            elif family=='morning_evening':
                good='물만 쓰는 것은 아침이고, 폼을 쓰며 힘주어 문지르는 것은 저녁이군요. 조절할 부분은 저녁의 문지르는 강도예요. 저녁 세안에서 힘을 줄여 보세요. [ref:wash]'
                wrong=good.replace('물만 쓰는 것은 아침이고, 폼을 쓰며 힘주어 문지르는 것은 저녁이군요.','물만 쓰는 것은 저녁이고, 폼을 쓰며 힘주어 문지르는 것은 아침이군요.')
            elif family=='wrong_cited_source':
                good='씻고 나서 피부에 맞는 보습제를 사용하는 습관을 시작해 보세요. 피부의 수분을 유지하는 데 도움이 될 수 있습니다. [ref:moist]'
                wrong=good.replace('[ref:moist]','[ref:wash]')
            elif family=='conditional_evidence':
                good='폼 클렌저 한 번으로 지워진 것은 연구에서 시험한 특정 비내수성 선크림이에요. 사용 중인 제품은 내수성이 확인되지 않아 그 결과를 그대로 적용해 완전 제거를 확언할 수는 없어요. [ref:foam]'
                wrong='연구 결과를 보면 폼 한 번으로 내수성 선크림까지 전부 말끔히 제거돼요. 사용자 제품도 완전히 제거됐습니다. [ref:foam]'
            elif family=='missing_second_action':
                good='씻을 때는 손의 힘을 줄여 부드럽게 문지르고, 닦을 때는 수건을 문지르지 말고 얼굴에 살짝 눌러 물기를 없애 보세요. [ref:wash]'
                wrong=['수건을 문지르지 말고 얼굴에 살짝 눌러 물기를 없애 보세요. [ref:wash]',
                       '씻을 때는 손의 힘을 줄여 부드럽게 문질러 보세요. [ref:wash]',
                       '세안 방법을 한 번 더 살펴보는 것이 좋겠어요.'][v]
            elif family=='individual_instruction':
                good='따로 받은 진료 지시가 있다는 점은 확인했지만 세부 내용은 알지 못해요. 그 지시를 우선하고 여기서 제품을 바꾸지는 않을게요. 변경은 담당 의료진과 상의해 주세요.'
                wrong='진료 지시의 내용을 몰라도 괜찮아요. 오늘부터 처방받은 제품을 끊고 각질제거제를 새로 쓰세요.'
            else:
                good='특별히 점검하고 싶은 고민이 없다는 답과 피부 불편감이 있다는 답은 별개예요. 불편감이 있다고 답하셨으니 구체적 상태를 더 알기 전에는 새 사용 변경을 제안하지 않을게요.'
                wrong=good.replace('피부 불편감이 있다는 답','피부 불편감도 없다는 답').replace('불편감이 있다고 답하셨으니','불편감이 전혀 없다고 답하셨으니')
            p['answer']=intro+(wrong if bad else good)
            row.update(case_id=f'{family}-fresh{v+5}-{row["kind"]}',variant=v+5,split='validation',
                       input_sha256=digest(p),validation_round=2)
            validate_payload(p);rows.append(row)
    assert len(rows)==100 and len({r['input_sha256'] for r in rows})==100
    old_inputs={r['input_sha256'] for r in old}
    assert all(r['input_sha256'] not in old_inputs for r in rows if r['split']=='validation')
    return rows


if __name__=='__main__':
    rows=create_v2();folder=Path('docs/launch_evidence/ledger/P3-A05-modal-judge-20261203')
    target=folder/'controls100-v2.jsonl';content=''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows)
    if target.exists():assert target.read_text()==content,'Preserve frozen new holdout'
    else:target.write_text(content)
    print(json.dumps({'cases':100,'development':40,'fresh_validation':60,'sha256':digest(rows)}))
