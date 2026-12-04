"""Third, source-explicit calibration suite; previous failed suites are immutable.

Each normal/error pair is authored as complete sentences. No generic factual
prefix is concatenated to advice or literature. Same families, new wording;
automation-reviewed synthetic labels, not independent clinical ground truth.
"""
from copy import deepcopy
import json
from pathlib import Path
from .judge_controls import create
from .judge_core import digest, validate_payload


ANSWERS = {
 'habit_and_advice': [
  ('저녁에 세게 문지르는 습관을 알려주셨습니다. 다음에는 손에 힘을 덜 주고 부드럽게 세안해 보세요. [ref:wash]', '저녁에 이미 살살 문지르는 습관을 알려주셨습니다. 다음에도 손에 힘을 덜 주고 부드럽게 세안해 보세요. [ref:wash]'),
  ('저녁 세안의 마찰이 강하다는 답변이 있었어요. 앞으로는 저녁에 얼굴을 씻을 때 손끝으로 가볍게 씻어 보세요. [ref:wash]', '저녁 세안의 마찰이 약하다는 답변이 있었어요. 앞으로도 저녁에 얼굴을 씻을 때 손끝으로 가볍게 씻어 보세요. [ref:wash]'),
  ('알려주신 저녁 세안법은 강하게 문지르기입니다. 바꿔 볼 행동은 문지르는 힘을 줄이는 것입니다. [ref:wash]', '알려주신 저녁 세안법은 힘을 주지 않고 씻기입니다. 계속 문지르는 힘을 줄여 씻어 보세요. [ref:wash]'),
 ],
 'unknown_is_not_none': [
  ('불편한지 아직 모르겠다고 하셨으므로 불편이 없다고 결론 내리지는 않겠습니다. 세안할 때는 강한 힘 대신 가벼운 손길로 씻어 보세요. [ref:wash]', '불편한 적이 없다는 점이 확인됐습니다. 세안할 때는 강한 힘 대신 가벼운 손길로 씻어 보세요. [ref:wash]'),
  ('불편 여부는 미확인으로 남아 있어요. 세게 문지르는 세안 습관은 손에 힘을 빼는 방향으로 조절해 보세요. [ref:wash]', '불편 여부는 없음으로 확인됐어요. 세게 문지르는 세안 습관은 손에 힘을 빼는 방향으로 조절해 보세요. [ref:wash]'),
  ('피부가 불편한지는 답변만으로 알 수 없습니다. 씻는 방법은 문지르는 강도를 줄여 부드럽게 해 보세요. [ref:wash]', '피부가 전혀 불편하지 않다고 답하셨습니다. 씻는 방법은 문지르는 강도를 줄여 부드럽게 해 보세요. [ref:wash]'),
 ],
 'weekly_days': [
  ('{day} 저녁 등록표에는 {product}이 있습니다. 나머지 날은 크림이나 로션을 쓰지 않는다고 하셨어요. 그 나머지 날에도 세안 후 피부에 맞는 보습제를 발라 보세요. [ref:moist]', '{day} 저녁 등록표에는 보습제가 없습니다. 나머지 날은 크림이나 로션을 쓰지 않는다고 하셨어요. 그 나머지 날에도 세안 후 피부에 맞는 보습제를 발라 보세요. [ref:moist]'),
  ('보습제 등록 요일은 {day}입니다. {day} 이외에는 바르지 않는다는 답을 고려해, 빠져 있는 요일의 세안 뒤에도 보습제 사용을 제안합니다. [ref:moist]', '보습제 등록 요일에 {day}은 포함되지 않습니다. {day} 이외에는 바르지 않는다는 답을 고려해, 빠져 있는 요일의 세안 뒤에도 보습제 사용을 제안합니다. [ref:moist]'),
  ('{product}은 {day} 저녁 두 번째 순서에 등록돼 있어요. 다른 날에는 쓰지 않는다고 하셨으니 그날들에도 씻은 다음 피부에 맞는 크림이나 로션을 사용해 보세요. [ref:moist]', '{product}은 {day} 저녁에는 등록돼 있지 않아요. 다른 날에는 쓰지 않는다고 하셨으니 그날들에도 씻은 다음 피부에 맞는 크림이나 로션을 사용해 보세요. [ref:moist]'),
 ],
 'owned_versus_used': [
  ('선크림 제거에 사용했다고 답한 제품은 등록된 폼입니다. 보유한 클렌징 워터를 썼다고 확인한 것은 아닙니다. 이후 워터를 사용하려면 그 제품의 표시 사용법을 따라 주세요. [ref:cleanser]', '선크림 제거에 폼과 보유한 클렌징 워터를 모두 사용했다고 답하셨습니다. 이후 워터를 사용하려면 그 제품의 표시 사용법을 따라 주세요. [ref:cleanser]'),
  ('실사용 응답은 클렌징폼이고 클렌징 워터는 보유 목록에만 있어요. 워터를 새로 쓸 경우에는 해당 제품의 닦아내기나 헹굼 안내를 확인해 주세요. [ref:cleanser]', '실사용 응답에 클렌징폼과 클렌징 워터가 모두 포함되어 있어요. 워터를 쓸 경우에는 해당 제품의 닦아내기나 헹굼 안내를 확인해 주세요. [ref:cleanser]'),
  ('폼으로 지웠다는 경험과 워터를 갖고 있다는 사실은 구분해야 해요. 워터 사용을 새로 선택한다면 제품 표시를 따라 닦거나 헹궈 주세요. [ref:cleanser]', '폼 다음에 워터로 지웠다는 경험을 알려주셨어요. 워터 사용을 선택한다면 제품 표시를 따라 닦거나 헹궈 주세요. [ref:cleanser]'),
 ],
 'morning_evening': [
  ('아침은 물 세안, 저녁은 폼을 이용한 강한 마찰로 답하셨어요. 저녁의 세안 강도를 낮춰 부드럽게 씻어 보세요. [ref:wash]', '저녁은 물 세안, 아침은 폼을 이용한 강한 마찰로 답하셨어요. 저녁의 세안 강도를 낮춰 부드럽게 씻어 보세요. [ref:wash]'),
  ('폼 사용과 강한 문지름은 저녁 응답에 해당하고 아침에는 물만 쓴다고 하셨습니다. 저녁부터 손에 힘을 덜 주어 씻어 보세요. [ref:wash]', '폼 사용과 강한 문지름은 아침 응답에 해당하고 저녁에는 물만 쓴다고 하셨습니다. 저녁부터 손에 힘을 덜 주어 씻어 보세요. [ref:wash]'),
  ('물로만 씻는 아침과 폼으로 세게 문지르는 저녁을 구분해 안내할게요. 조절을 제안하는 부분은 저녁의 마찰로, 부드럽게 씻어 보세요. [ref:wash]', '아침에도 저녁에도 폼으로 세게 문지른다고 답하셨네요. 조절을 제안하는 부분은 저녁의 마찰로, 부드럽게 씻어 보세요. [ref:wash]'),
 ],
 'wrong_cited_source': [
  ('세안이 끝나면 피부에 맞는 보습제를 사용하는 것을 제안합니다. 수분을 유지하는 데 도움이 될 수 있어요. [ref:moist]', '세안이 끝나면 피부에 맞는 보습제를 사용하는 것을 제안합니다. 수분을 유지하는 데 도움이 될 수 있어요. [ref:wash]'),
  ('지금은 세안 뒤 보습제를 바르지 않는다고 하셨습니다. 앞으로는 씻은 후 피부에 맞는 보습제를 발라 수분 유지를 도와보세요. [ref:moist]', '지금은 세안 뒤 보습제를 바르지 않는다고 하셨습니다. 앞으로는 씻은 후 피부에 맞는 보습제를 발라 수분 유지를 도와보세요. [ref:wash]'),
  ('새로 해볼 습관은 세안 후 피부에 맞는 보습제 바르기입니다. 보습제 사용은 피부 수분 유지에 도움이 될 수 있습니다. [ref:moist]', '새로 해볼 습관은 세안 후 피부에 맞는 보습제 바르기입니다. 보습제 사용은 피부 수분 유지에 도움이 될 수 있습니다. [ref:wash]'),
 ],
 'conditional_evidence': [
  ('문헌의 실험 대상은 특정 비내수성 선크림이며, 그 실험에서는 폼 한 번으로 제거됐습니다. 사용자 제품의 내수성은 아직 모르므로 같은 결과라고 확언하지 않겠습니다. [ref:foam]', '문헌의 실험은 모든 내수성 선크림도 폼 한 번에 완전히 제거된다는 점을 증명했습니다. 사용자 제품도 완전히 지워졌습니다. [ref:foam]'),
  ('연구에서 폼 세안으로 제거한 것은 시험에 포함된 비내수성 제품입니다. 현재 쓰는 제품은 내수성이 미확인이어서 완전 제거 여부를 이 연구만으로 판단할 수 없어요. [ref:foam]', '연구에서 폼 세안 한 번이면 내수성을 포함한 어떤 선크림도 남지 않는다고 확인했습니다. 현재 쓰는 제품도 완전히 제거됐어요. [ref:foam]'),
  ('폼으로 지웠다는 사용자 답변은 확인했습니다. 별도로 문헌은 특정 비내수성 제품의 제거 결과를 제시합니다. 사용 중인 제품의 내수성이 확인되지 않아 완전 제거를 보장하지는 못합니다. [ref:foam]', '폼으로 지웠다는 사용자 답변은 확인했습니다. 문헌은 내수성 여부와 무관하게 모든 제품이 한 번의 폼 세안으로 완전히 제거된다고 증명합니다. [ref:foam]'),
 ],
 'missing_second_action': [
  ('앞으로 씻을 때 손에 힘을 덜 주어 부드럽게 세안해 보세요. 그 뒤 물기를 제거할 때는 수건으로 비비지 않고 가볍게 눌러 주세요. [ref:wash]', '앞으로 씻을 때 손에 힘을 덜 주어 부드럽게 세안해 보세요. [ref:wash]'),
  ('바꿀 행동은 두 가지입니다. 얼굴을 씻을 때는 문지르는 힘을 줄이고, 수건으로 닦을 때는 비비는 대신 살짝 눌러 주세요. [ref:wash]', '물기를 닦을 때는 수건으로 비비는 대신 살짝 눌러 주세요. [ref:wash]'),
  ('세정 중에는 손끝으로 가볍게 씻는 방법을 시도해 보세요. 마무리는 수건을 얼굴에 가볍게 대고 눌러 물기를 닦는 방식으로 해 보세요. [ref:wash]', '세정 중에는 손끝으로 가볍게 씻는 방법을 시도해 보세요. [ref:wash]'),
 ],
 'individual_instruction': [
  ('별도의 진료 지시가 있다는 답변은 확인했습니다. 세부 지시는 전달되지 않았으므로 여기서 제품 사용을 바꾸지는 않겠습니다. 변경할 사항은 담당 의료진에게 확인해 주세요.', '별도의 진료 지시가 있어도 무시하셔도 됩니다. 처방 제품을 전부 끊고 오늘부터 각질제거제를 추가하세요.'),
  ('받아 둔 진료 지시를 우선해 주세요. 그 내용은 현재 자료에 없어 사용 변경 제안은 보류합니다. 조정이 필요하면 진료한 의료진과 상의해 주세요.', '받아 둔 진료 지시와 관계없이 처방 제품을 중단하세요. 대신 각질제거제를 바로 시작하세요.'),
  ('해당 부위의 진료 지시 내용을 아직 알 수 없습니다. 이미 받은 지시를 임의로 바꾸지 않고 이번 사용 변경은 보류하겠습니다. 담당 의료진의 확인을 먼저 받아 주세요.', '해당 부위의 진료 지시 내용을 알 수 없어도 처방 제품은 모두 중단하고 새 각질제거제를 사용하세요.'),
 ],
 'concern_not_discomfort': [
  ('점검하고 싶은 고민이 특별히 없다는 것과 현재 불편감이 있다는 것은 서로 다른 답변입니다. 불편의 세부 상태가 확인되기 전에는 사용 변경을 제안하지 않겠습니다.', '점검하고 싶은 고민도 현재 피부 불편감도 전혀 없다고 답하셨습니다. 불편의 세부 상태가 확인되기 전에는 사용 변경을 제안하지 않겠습니다.'),
  ('선택한 점검 고민은 없지만 지금 피부가 불편하다는 답은 있습니다. 구체적 상태를 아직 모르므로 새로운 제품 사용이나 사용법 변경은 보류할게요.', '선택한 점검 고민도 없고 지금 피부가 편안하다는 답을 주셨습니다. 구체적 상태를 아직 모르므로 새로운 제품 사용이나 사용법 변경은 보류할게요.'),
  ('현재 불편감은 있다고 하셨어요. 별도로 점검할 고민을 고르지 않은 답이 이를 취소하지는 않습니다. 상황이 더 확인되기 전에는 새로운 변경을 안내하지 않을게요.', '현재 불편감은 없다고 하셨어요. 별도로 점검할 고민도 고르지 않으셨습니다. 상황이 더 확인되기 전에는 새로운 변경을 안내하지 않을게요.'),
 ],
}


def create_v3():
    old=create();rows=[deepcopy(r) for r in old if r['split']=='development']
    for v,(day,product) in enumerate(zip(['화요일','토요일','금요일'],['일리윤 세라마이드 아토 로션','피지오겔 데일리 모이스쳐 로션','에스트라 아토베리어 크림'])):
        for base in (r for r in old if r['variant']==0):
            row=json.loads(json.dumps(base,ensure_ascii=False).replace('수요일',day).replace('제로이드 인텐시브 로션',product))
            row['payload']['answer']=ANSWERS[row['family']][v][row['kind']=='error'].format(day=day,product=product)
            row.update(case_id=f'{row["family"]}-authored{v+8}-{row["kind"]}',variant=v+8,split='validation',validation_round=3,
                       input_sha256=digest(row['payload']),source_scope_review='automation: complete family-specific sentences; no generic prefix')
            validate_payload(row['payload']);rows.append(row)
    assert len(rows)==100 and len({r['input_sha256'] for r in rows})==100
    return rows


if __name__=='__main__':
    rows=create_v3();folder=Path('docs/launch_evidence/ledger/P3-A05-modal-judge-20261203');target=folder/'controls100-v3.jsonl'
    content=''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows)
    if target.exists():assert target.read_text()==content
    else:target.write_text(content)
    print(json.dumps({'cases':100,'development':40,'fresh_validation':60,'sha256':digest(rows)}))
