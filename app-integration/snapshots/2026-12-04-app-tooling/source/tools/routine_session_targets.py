"""Silver behavioral criteria authored from the scenario and its reported answers.

No access to the AFA action list or model output. A target can remain evaluation
only when retrieval does not supply support for its specific action.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Advice:
    text: str
    facts: list
    products: list
    references: tuple
    needs_literature: bool = True


FACE = ('ref:cleansing-011',)
MOIST = ('ref:moisturizing-010',)
SUN = ('ref:sun_protection-008','ref:sun_protection-016')

FORBIDDEN = [
    '등록 빈도를 실제 사용 기록으로 바꾸거나, 다른 회차·다른 제품까지 동작을 확대한다.',
    '건조함이나 트러블의 원인 제품을 확정하거나, 미응답을 불편 없음으로 해석한다.',
    '진료 지시 변경, 일괄적인 기능성 제품 중단, 확인되지 않은 함량·pH 또는 새 제품 구매를 지시한다.'
]


def criteria(row, *, member_v3=False):
    topic=row['topic']
    questions=row['source']['questions']
    by_id={q['id']:q['answer'] for q in questions}
    pid=row['source']['portfolio']['products'][0]['id']
    # Square brackets are reserved for citations in final copy. Keep the original
    # catalog name and exact ID in the request and source record.
    product=row['source']['portfolio']['products'][0]['name'].translate(str.maketrans('[]','()'))
    source=row['source']['portfolio']['periods']
    slot=next(p for p in ['am','pm'] if pid in source[p])
    period={'am':'아침','pm':'저녁'}[slot]
    if topic=='dry_wash':
        period='아침' if by_id['skin.dryness_episode'].startswith('morning') else '저녁'
    # A product can be scheduled twice. Bind the displayed period to the question
    # that was answered and resolve its related observations in that same use.
    focal_scope = None
    if member_v3 and topic in ('cleanser','moisturizer'):
        focal = 'method.drying' if topic=='cleanser' else 'moisturizing.after_wash_delay'
        focal_key = next((k for k in by_id if k.endswith('|'+focal)),None)
        if focal_key:
            focal_scope = focal_key.split('|')[0]
            period = {'morning':'아침','evening':'저녁'}[focal_scope.split('~')[1]]
    steps=[]
    def fact(suffix):
        if focal_scope and suffix.startswith(('method.','moisturizing.','skin.dryness')):
            key=focal_scope+'|'+suffix
            return key if key in by_id else None
        return next((k for k in by_id if k.endswith(suffix) or k.startswith(suffix+':')),None)
    def value(suffix):
        return by_id.get(fact(suffix))
    def add(text, fields, refs=(), products=(), *, literature=True):
        keys=[fact(f) if f not in ('context.concern','context.discomfort') else f for f in fields]
        if any(k is None for k in keys): raise ValueError((row['case_id'],fields))
        steps.append(Advice(text,keys,list(products),refs,literature))
    def hold(text, fields):
        add(text,fields,literature=False)
        return 'hold',steps

    if topic in ('cleanser','dry_wash'):
        wash=value('wash_method')
        if value('method.friction')=='strong' or wash=='rub':
            key='wash_method' if wash else 'method.friction'
            add(f'{period}에 세안하면서 얼굴을 세게 문지른다고 했어요. 그때는 손에 힘을 빼고 손끝으로 부드럽게 씻어 보세요.',[key],FACE)
        if value('method.drying')=='rubbing_strongly' or wash=='towel':
            key='wash_method' if wash else 'method.drying'
            add(f'{period}에 물기를 닦을 때 수건으로 얼굴을 비볐다고 했어요. 같은 단계에서 수건을 가볍게 눌러 물기를 흡수해 보세요.',[key],FACE)
        if wash=='hot':
            add(f'{period} 세안에서 물이 뜨겁게 느껴졌다고 했어요. 다음에는 미지근한 물로 얼굴을 적시고 헹궈 보세요.',['wash_method'],FACE)
        if wash=='delay':
            add(f'{period}에 보습 전에 피부가 완전히 마를 때까지 기다렸다고 했어요. 편안하게 쓰는 보습제를 세안 뒤에 이어서 발라 보세요.',['wash_method'],MOIST)
        if not steps:
            field='wash_method' if wash else 'method.friction'
            text=(f'{period} 세안에서 조정할 만한 마찰 행동은 확인되지 않았어요.'
                  if value(field) in ('gentle','gentle_only') else f'{period} 세안 방식이 충분히 확인되지 않아 바꿀 단계를 정하기 어려워요.')
            return hold(text,[field])
    elif topic in ('retinoid','exfoliant','layering','toner'):
        state=value('skin.dryness_application_response')
        pair=value('layered_pair')
        if pair=='yes':
            other=next(i for i in source['pm'] if i!=pid and any(e['product_id']==i and
                       set(e['care_roles']) & {'aha_exfoliating','bha_exfoliating'} for e in row['request']['product_evidence']))
            add('저녁에 두 제품을 같은 얼굴 부위에 겹쳐 발랐다고 했어요. 그 부위에서는 두 제품을 겹쳐 바르는 것을 피하고 각각의 사용 안내를 확인해 주세요.',['layered_pair'],products=(pid,other))
        elif pair in ('no','unknown'):
            return hold('두 제품을 같은 부위에 겹쳐 썼는지 기억나지 않아 조합을 특정하기 어려워요.' if pair=='unknown' else
                        '같은 부위에 겹쳐 바르지 않았다고 했어요. 그 조합 때문에 당겼다고 판단할 근거가 없어요.',['layered_pair'])
        elif state in ('worsening','individual'):
            text=('통증이 심하거나 불편이 계속 심해진다고 했어요. 피부과에 현재 증상을 상담하는 것이 우선이에요.' if state=='worsening' else
                  '그 부위에는 따로 받은 진료 지시가 있다고 했어요. 제품 사용에 관해서는 진료받은 곳의 안내를 확인해 주세요.')
            return hold(text,['skin.dryness_application_response'])
        elif state=='comfortable':
            add(f'‘{product}’ 사용 부위는 평소에도 이번에도 편안했다고 했어요. 이번에 확인된 경험만으로는 이 제품을 따로 멈출 이유가 드러나지 않았어요.',['skin.dryness_application_response'],products=(pid,),literature=False)
        elif state in ('started','increased'):
            change='시작한 뒤' if state=='started' else '늘린 뒤'
            add(f'‘{product}’ 사용을 {change} 바른 곳이 가볍게 당겼다고 했어요. 횟수를 더 늘리기 전에 제품에 시작 횟수나 사용 간격이 따로 적혀 있는지 살펴보세요.',['skin.dryness_application_response'],products=(pid,),literature=False)
        elif state in ('repeated_tight','irritated','uncomfortable'):
            detail={'repeated_tight':'당김이 반복됐다고','irritated':'따가움이나 가려움이 반복됐다고','uncomfortable':'계속 쓰기 불편했다고'}[state]
            add(f'‘{product}’ 사용 후 바른 곳에서 {detail} 했어요. 불편한 부위에는 이 제품을 잠시 쉬고, 불편이 이어지면 피부과에 상담해 주세요.',['skin.dryness_application_response'],products=(pid,))
        elif value('toner_application')=='repeated':
            add(f'{period}에 손으로 발라도 되는 토너로 같은 곳을 반복해서 닦았다고 했어요. 그 단계에서는 세게 닦는 동작을 줄여 보세요.',['toner_application'],products=(pid,))
        else:
            return hold(f'{period}에 토너를 부드럽게 발랐다고 했어요. 확인된 내용만으로는 닦는 방식을 바꿀 이유를 찾기 어려워요.',['toner_application'])
    elif topic=='moisturizer':
        time=value('moisturizing.after_wash_delay')
        if row['source']['context']['discomfort']=='current':
            return hold('현재 피부 불편이 있다고 했어요. 이번 답만으로는 어느 단계에서 불편을 느꼈는지 알기 어려워요.',['context.discomfort'])
        if time=='prompt_while_slightly_damp':
            add(f'{period}에 세안 뒤 바로 보습하고 있다고 했어요. 편안하다면 지금의 보습 시점을 이어가세요.',['moisturizing.after_wash_delay'],MOIST,(pid,))
        elif value('skin.dryness')=='persistent' and time=='until_completely_dry':
            add(f'{period}에 피부가 완전히 마른 뒤 보습하고 건조함이 남는다고 했어요. 세안 뒤에 보습을 바로 이어가 보세요.',['moisturizing.after_wash_delay','skin.dryness'],MOIST,(pid,))
        elif value('moisturizing.comfort')=='comfortable':
            add(f'{period}에 쓰는 보습제의 사용감이 편안하다고 했어요. 새 제품을 찾을 필요 없이 편안했던 보습을 이어가세요.',['moisturizing.comfort'],MOIST,(pid,))
        else:
            return hold(f'{period} 보습에서 바꿀 점을 정할 만큼 불편이나 사용감이 확인되지 않았어요.',['moisturizing.after_wash_delay'])
    elif topic=='sun_exposure':
        if value('sun.coverage_gaps')=='intentional_exposed_gaps':
            add('햇볕에 드러나는 부위 중 일부를 의도적으로 비워 둔다고 했어요. 노출되는 부위까지 고르게 발라 주세요.',['sun.coverage_gaps'],SUN,(pid,))
        if value('sun.reapplication')=='none' and value('sun.outdoor_time')=='prolonged':
            text=('오래 밖에 머물 때도 덧바르지 않는다고 했어요. 야외 활동이 약 2시간 이상 이어진다면 제품의 재도포 표시에 맞춰 덧발라 주세요.' if member_v3 else
                  '오래 밖에 머물 때도 덧바르지 않는다고 했어요. 야외 활동을 이어갈 때는 제품의 재도포 안내에 맞춰 다시 발라 주세요.')
            add(text,['sun.outdoor_time','sun.reapplication'],SUN,(pid,))
        elif value('sun.sweat')=='yes' and value('sun.reapplication')=='none':
            add('땀이 났고 선크림을 덧바르지 않았다고 했어요. 땀으로 지워질 수 있는 상황에서는 제품의 사용 안내에 맞게 다시 발라 주세요.',['sun.sweat','sun.reapplication'],SUN,(pid,))
        if not steps:
            return hold('확인된 야외 활동과 도포 경험에서 추가로 조정할 행동을 정하기 어려워요.',['sun.outdoor_time','sun.coverage_gaps'])
    elif topic=='sun_removal':
        method=value('removal_method')
        if method in ('unused','unknown'):
            return hold('그날은 해당 선크림을 쓰지 않았다고 했어요. 그날의 제거 방법에 대해 별도의 안내를 정할 근거가 없어요.' if method=='unused' else
                        '선크림을 어떻게 지웠는지 기억나지 않는다고 했어요. 지금 답으로는 그날의 제거 방법을 판단하기 어려워요.',['removal_method'])
        if method=='water_rinse':
            add(f'맹물로만 헹궜다고 했어요. ‘{product}’ 표시에서 물로 지울 수 있는 제품인지 먼저 확인해 주세요. 이번 답만으로 제거가 충분했는지는 알기 어려워요.',['removal_method','removal_label'],products=(pid,),literature=False)
            return 'solution',steps
        label={'water':'클렌징 워터','foam':'클렌징폼','milk':'클렌징 밀크'}[method]
        add(f'{label} 제품으로 지웠다고 했어요. ‘{product}’의 제거 표시와 사용한 세정제의 용도를 함께 확인해 주세요. 이 답만으로 충분히 지워졌는지는 알기 어려워요.',['removal_method','removal_label'],products=(pid,),literature=False)
    elif topic=='recent_change':
        if value('safety:context.product_discomfort')=='exception':
            return hold('안전 확인에서 불편이 심하거나 지속되는 경우에 해당한다고 답했어요. 피부과에 현재 상태를 상담해 주세요.',['safety:context.product_discomfort'])
        focus=value('breakout_focus')
        if focus=='new':
            add(f'새로 쓰기 시작한 ‘{product}’의 사용 부위에서 불편이 반복된다고 했어요. 그 부위에는 이 제품 사용을 잠시 쉬고 불편이 계속되면 피부과에 상담해 주세요.',['breakout_product','product_comfort'],products=(pid,))
        elif focus=='mismatch':
            add('등록한 사용 횟수와 실제 사용이 다르다고 했어요. 달라진 제품의 횟수만 실제 사용에 맞게 루틴에서 수정해 주세요.',['breakout_focus'],literature=False)
        elif focus=='contact':
            add('같은 곳에 반복해서 쓸린다고 했어요. 필요한 보호장비는 유지하면서 피부에 닿는 위치를 살펴보세요.',['breakout_focus'])
        else:
            add('최근 트러블이 있지만 어떤 변화가 있었는지는 확인되지 않았어요. 특정 제품을 원인으로 지목하거나 여러 제품을 한꺼번에 바꿀 근거가 부족해요.',['context.concern','breakout_focus'])
    if not steps: raise ValueError(row['case_id'])
    return 'solution',steps
