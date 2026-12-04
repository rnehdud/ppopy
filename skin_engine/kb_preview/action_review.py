"""Development app decisions based on confirmed, scoped KB results."""
from .app_bridge import digest

COPY = {
    'cleanse': ('저녁에는 미온수로 부드럽게 씻어 보세요.', '오늘 저녁에는 물을 미지근하게 맞추고, 얼굴을 세게 문지르지 않고 씻어 보세요.'),
    'maintain': ('지금 보습 루틴을 유지해도 좋아요.', '지금 쓰는 크림을 바른 뒤 피부가 편안하고 건조하지 않다면 그대로 사용하세요.'),
    'eye': ('눈 주변에는 이 선크림 사용을 잠시 피해 주세요.', '외출할 때는 챙이 넓은 모자나 자외선 차단 선글라스로 눈 주변을 보호해 주세요.'),
    'pair': ('두 세럼은 사용하는 때를 나눠 보세요.', '순수 비타민C 세럼과 카퍼펩타이드 세럼은 같은 부위에 한 번에 겹쳐 바르지 않는 것을 기본으로 안내해요. 함께 쓰도록 별도 안내를 받았다면 그 지침을 먼저 확인해 주세요.'),
}
EYE = '지금 눈이 심하게 아프거나 통증이 계속되나요? 또는 평소와 다르게 흐리게 보이나요?'
PAIR = '제품 사용법이나 전문가 안내에 두 세럼을 함께 쓰라는 지침이 있나요?'
MESSAGES = {
    'eye': {'yes':'지금은 루틴 점검을 마치고, 신속하게 안과 진료를 받아 주세요.',
            'no':'눈 주변에는 이 제품 사용을 피해 주세요. 눈시림이 계속되면 안과에 상담해 주세요.',
            'skip':'심한 통증이나 시야 변화가 있으면 신속하게 안과 진료를 받아 주세요.'},
    'pair': {'yes':'지금 루틴을 바꾸기 전에, 그 지침이 이 두 제품에 해당하는지 먼저 확인해 주세요.',
             'no':'두 세럼은 서로 다른 때에 사용해 보세요.',
             'skip':'별도 지침은 아직 확인되지 않았어요. 두 제품을 겹쳐 쓰지 않는 기본 안내를 참고해 주세요.'},
}


def choose(doc, result):
    if result['confirmation_required']:
        return
    uses = {u['id']: u for u in result['engine_input']['uses']}
    def observed(uid, field):
        obs = doc.get('app_observations', {}).get(uid, {}).get(field, {})
        return obs.get('value') if obs.get('state') == 'known' else None
    def cards(cid, status):
        return [r for r in result['results'] if r['card_id'] == cid and r['comparison_status'] == status]
    # Known severe symptoms take precedence across use events.
    for severity in ('severe_persistent', 'recurrent'):
        for r in result['results']:
            if r['card_id'] == 'B-P06' and r['comparison_status'] in ('difference','exception'):
                uid = r['scope'][0]
                if observed(uid,'skin.eye_stinging') == severity:
                    return 'eye', [uid], severity
    if any(r['comparison_status'] in ('exception','conflicting') for r in result['results']):
        return
    for r in cards('B-G18','difference'):
        if r.get('reason') == 'service_default':
            return 'pair', r['scope'], None
    if doc['context']['discomfort'] != 'none':
        return
    hot = {r['scope'][0] for r in cards('B-C01','difference')}
    for r in cards('B-C02','difference'):
        uid = r['scope'][0]
        if uid in hot and uses[uid]['session']=='evening' and observed(uid,'method.water_temperature')=='hot' and observed(uid,'method.friction')=='strong':
            return 'cleanse', [uid], None
    if any(r['comparison_status'] in ('difference','exception','conflicting') for r in result['results']):
        return
    comfortable = {}
    for r in cards('B-M02','aligned'):
        uid = r['scope'][0]
        if observed(uid,'skin.dryness')=='none' and observed(uid,'moisturizing.comfort')=='comfortable':
            use = uses[uid]
            comfortable.setdefault((use['product_id'],use['site']), {})[use['session']] = uid
    for sessions in comfortable.values():
        if 'morning' in sessions and 'evening' in sessions:
            return 'maintain', [sessions['morning'],sessions['evening']], None


def presentation(doc, result, editing=False):
    match = choose(doc, result)
    if not match:
        return None
    kind, scope, severity = match
    events = [u for u in result['engine_input']['uses'] if u['id'] in scope]
    eye_observation = doc.get('app_observations',{}).get(scope[0],{}).get('skin.eye_stinging') if kind=='eye' else None
    key = digest([kind, [(u['id'],u['product_id'],u['session'],u['site']) for u in events],eye_observation])
    answer = doc.get('action_review_answers',{}).get(key)
    editable = answer is not None
    if kind=='eye' and severity=='severe_persistent':
        answer='yes'
        editable=False
    if kind=='pair' and editing:
        instructions=[u.get('instruction') for u in events]
        if 'individual_plan' in instructions or all(i=='none' for i in instructions):
            answer='yes' if 'individual_plan' in instructions else 'no'
            editable=False
    question = None
    if answer is None:
        if kind=='eye': question=EYE
        elif kind=='pair' and editing: question=PAIR
    title, body = COPY[kind]
    return {'kind':kind,'scope':scope,'key':key,'title':title,'body':body,
            'question':question,'answer':answer,
            'message':MESSAGES.get(kind,{}).get(answer) if kind!='pair' or editing else None,
            'can_revise':editable and (kind=='eye' or editing),
            'editing':editing and kind=='pair','allow_change':editing and kind=='pair' and answer=='no'}


def attach(result, card):
    result['action_review']=card
    result['questions']=[]
    result['available_questions']=[]
    result['agent']={'mode':'code_policy','actual_llm_called':False,
                     'choice':{'action':'ask' if card['question'] else 'present','target_ids':[], 'interpretations':[]},
                     'reason_text':'확인된 사용 범위의 행동 안내'}
    result['question_stop_reason']='action_review_pending' if card['question'] else 'action_review_complete'
    result['metrics']['additional_questions']=int(bool(card['question']))
    return result
