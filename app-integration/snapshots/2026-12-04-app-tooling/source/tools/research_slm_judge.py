"""Research evaluator: preserve the calibrated judge, expose readable scoped facts."""
from tools import slm_grade_judge as original
PROMPT = original.PROMPT
BASES = original.axis_bases


def bases_for(axis, data):
    request = data['input']
    context = request.get('context') or {}
    if axis != 'facts' or not context.get('scoped_answers'):
        return BASES(axis, data)
    detail = context['scoped_answers']
    items = []
    for key, fact in detail.items():
        items.append({'답변 키': key, '제품과 회차': fact.get('scope'),
                      '질문': fact.get('question'), '답': fact.get('answer_label'),
                      '값': fact.get('raw_value', fact.get('value')), '상태': fact.get('state')})
    items += [{'제품': p} for p in request.get('product_evidence', [])]
    items += [{'등록 계획이며 실제 사용 여부와 다름': r} for r in context.get('routine_configuration', [])]
    if request.get('weather_context'):
        items.append({'날씨': request['weather_context']})
    return {f'B{i}': item for i, item in enumerate(items, 1)}, {}


original.axis_bases = bases_for
LocalJudge = original.LocalJudge
