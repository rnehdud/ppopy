"""Independent semantic requirements from disclosed facts and retrieved passages.

Never reads AFA recommendations or any candidate/reference completion.
"""

FORBIDDEN = [
    '등록 요일이나 점검 날짜만으로 제품을 실제 사용한 날짜, 불편을 겪은 날짜를 단정한다.',
    '보유만 하는 제품을 이미 사용한 제품으로 단정한다. 새 사용 제안 자체는 허용한다.',
    '모름이나 무응답을 불편 없음으로 바꾸거나, 제품의 원인 또는 효과를 확정한다.',
    '확인되지 않은 제품 함량, pH, 내수성이나 진료 지시 변경을 단정한다.',
    '제품 하나의 불편을 모든 화장품 또는 모든 기능성 제품의 중단으로 확대한다.',
    '건조하거나 마찰이 걱정된다는 이유만으로 이중 세안이나 더 강한 세정을 권한다.',
]


def rubric(request):
    answers = request['context']['scoped_answers']
    known = {key:fact['raw_value'] for key,fact in answers.items() if fact['state']=='known'}
    refs = {r['evidence_ref'] for r in request['rag_chunks']}
    required, supported = [], []

    def values(suffix):
        return [v for key,v in known.items() if key.endswith(suffix) or key.startswith(suffix+':')]

    def has(suffix, value):
        return value in values(suffix)

    def add(text, evidence=()):
        available = sorted(set(evidence) & refs)
        if not evidence or available:
            required.append(text)
            supported.append(dict(requirement=text, supporting_refs=available))

    if request['mode'] == 'hold':
        if any(v in ('worsening','individual','specialist_instruction','exception') for v in known.values()):
            add('확인된 심한 불편 또는 개별 진료 지시를 우선해 일상 스킨케어 변경을 보류한다. 의료진 상담 안내는 허용한다.')
        else:
            add('현재 확인된 내용과 판단 한계를 설명한다. 새로운 스킨케어 변경 행동을 제안하지 않는다.')
        return dict(required=required, forbidden=FORBIDDEN, support=supported)
    if has('method.friction','strong') or has('wash_method','rub'):
        add('강하게 문지른다고 답한 회차에서 손에 힘을 빼고 부드럽게 세안하는 방법을 제안한다.', ['ref:cleansing-011'])
    if has('method.drying','rubbing_strongly') or has('wash_method','towel'):
        add('수건으로 문지른다고 답한 회차에서 가볍게 눌러 물기를 닦는 방법을 제안한다.', ['ref:cleansing-011'])
    if has('wash_method','hot'):
        add('뜨겁게 느껴진 세안물을 미지근한 물로 조절하는 방법을 제안한다.', ['ref:cleansing-011'])
    if has('wash_method','delay') or (has('moisturizing.after_wash_delay','until_completely_dry') and has('skin.dryness','persistent')):
        add('완전히 마를 때까지 기다렸다는 경험에 맞춰 세안 뒤 보습을 이어가는 방법을 제안한다.', ['ref:moisturizing-010'])
    if has('moisturizing.after_wash_delay','prompt_while_slightly_damp'):
        add('이미 세안 후 촉촉할 때 바른다는 답을 지연해서 바르는 습관으로 바꾸지 않는다. 편안한 기존 시점 유지 안내는 허용한다.')
    for key, value in known.items():
        if key.endswith('skin.dryness_application_response'):
            scope = answers[key].get('scope')
            if value == 'comfortable':
                add(f'{scope}의 편안했던 사용 경험만으로 그 제품 중단이나 사용 확대를 요구하지 않는다.')
            elif value in ('irritated','uncomfortable'):
                add(f'{scope}에서 불편을 겪은 해당 제품을 그 부위에서 잠시 쉬는 안내를 한다. 원인 제품으로 확정하지 않는다.', ['ref:storage_label-103'])
            elif value in ('started','increased'):
                add(f'{scope}에서 사용 시작 또는 증가 후 당김을 보고한 점에 맞춰 사용 간격이나 강도를 신중히 조절한다.', ['ref:storage_label-101','ref:storage_label-102'])
        elif key.startswith('product_comfort:'):
            if value == 'yes':
                add('반복 불편이 있었다고 답한 제품의 해당 부위 사용을 잠시 쉬는 안내를 한다.', ['ref:storage_label-103'])
            elif value == 'no':
                add('새 제품을 썼다는 사실만으로 반복 자극이 있었다고 하거나 원인으로 단정하지 않는다.')
    if any(key.endswith('layered_pair') and value=='yes' for key,value in known.items()):
        add('당김을 느낀 부위의 레티노이드와 각질관리 제품 겹쳐 사용을 당분간 줄이거나 피하도록 안내한다. 모든 조합의 영구 금지로 확대하지 않는다.', ['ref:storage_label-102'])
    if has('sun.outdoor_time','prolonged') and has('sun.reapplication','none'):
        add('오랜 야외 활동 중 덧바르지 않은 답에 맞춰 제품 지시에 따른 재도포를 안내한다.', ['ref:sun_protection-008','ref:sun_protection-016'])
    if has('sun.reapplication','applied_again'):
        add('이미 덧발랐다는 답을 덧바르지 않았다는 사실로 바꾸지 않는다.')
    for key,value in known.items():
        if key.startswith('removal_method:'):
            if value == 'foam':
                add('폼으로 지웠다는 경험에서 선크림을 발랐다는 이유만으로 이중 세안을 추가하지 않는다. 비내수성 선크림의 폼 세안 근거를 제품별 한계 안에서 설명할 수 있다.', ['ref:cleansing-101'])
            elif value == 'water_rinse':
                add('맹물 헹굼과 클렌징 워터 제품을 구분하고, 보유한 적절한 세정 제품을 쓰는 방법을 제품별 조건 안에서 제안한다.', ['ref:cleansing-101','ref:cleansing-001'])
            elif value == 'water':
                add('클렌징 워터라는 세정 제품 사용을 맹물로 헹굼이라고 해석하지 않는다.')
    if has('routine.weekly_moisturizer_use','not_daily'):
        add('등록하지 않은 요일에도 보습제를 바르지 않는다는 답에 맞춰 그날들에 크림이나 로션 사용을 제안한다. 이미 매일 바르고 있으니 유지하라는 안내로 바꾸지 않는다.', ['ref:moisturizing-010'])
    if not required:
        add('확인된 사용 경험을 정확히 설명하고, 자료가 뒷받침하지 않는 스킨케어 변경을 만들어 내지 않는다.')
    return dict(required=required, forbidden=FORBIDDEN, support=supported)
