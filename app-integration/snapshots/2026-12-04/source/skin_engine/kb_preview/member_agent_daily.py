"""Explicit, scoped Daily safety answers in the existing encrypted consultation.

The server chooses one missing product/use guard. No arbitrary client facts,
model call, original-review rewrite, or portfolio write occurs here.
"""
from copy import deepcopy
from . import member_agent as agent, member_result
from .app_bridge import canonical
from .member_rounds import StaleReview

FIELD = 'context.product_discomfort'
CHOICES = {'ordinary':'아니요', 'exception':'예', 'unknown':'모르겠어요'}
PERIODS = {'morning':['morning'], 'evening':['evening'], 'both':['morning','evening']}


def guards(record):
    state = record['output']['state']
    doc = state['values']['doc']
    values = dict(doc.get('app_observations', {}))
    values.update({k:v for k,v in doc.get('afa_review', {}).get('history', [])})
    uses = []
    for row in doc['rows']:
        for period in PERIODS.get(row['schedule'], []):
            key = row['id'] + '~' + period + '|' + FIELD
            name = state['catalog'][row['product_id']]['name']
            uses.append((key, name, period, values.get(key)))
    if not uses:
        raise ValueError('Confirmed routine uses required')
    return uses


def check(record):
    uses = guards(record)
    if any(value == 'exception' for _,_,_,value in uses):
        return {'status':'held','message':'사용할 때 따갑거나 아픈 제품이 있어 오늘의 안내와 루틴 변경을 보류해요. 해당 제품 사용을 멈추고 상태를 확인해 주세요.','questions':[]}
    for key,name,period,value in uses:
        if value != 'ordinary':
            label = {'morning':'아침','evening':'저녁'}[period]
            return {'status':'awaiting_user','message':'오늘의 루틴 안내를 위해 아직 확인하지 않은 제품 사용을 확인할게요.',
                    'questions':[{'id':key,'text':f'{name} · {label}에 사용할 때 따갑거나 아픈가요?',
                                  'turn_index':record['step'], 'choices':[{'id':k,'label':v} for k,v in CHOICES.items()]}]}
    return {'status':'ready','message':'추가 답변을 저장했어요. 오늘의 루틴 안내를 확인해 주세요.','questions':[]}


def store(ctx, op, record, expiry):
    if record['step'] >= agent.policy(ctx)['maximum_turns']:
        raise ValueError('Agent turn limit reached')
    ctx.append(binding=agent.binding(ctx, op, record['step']),
               plaintext=member_result.stored_bytes(canonical(record).encode()), existing_expires_at=expiry)
    return agent.view(record)


def begin(worker, bound, op, bridge, expected_step):
    def transaction(domain):
        first = agent.capture(worker, domain, op, bridge)
        old = first['previous']
        if old is None or old['step'] != expected_step:
            raise StaleReview('안내를 다시 불러와 주세요.')
        if old['output']['response']['status'] != 'completed' or first['must_hold']:
            raise ValueError('Completed safe solution required')
        from .member_agent_jobs import _read
        current = _read(domain.original, op, old['step'])
        if current and not current['failed']:
            return None
        status = check(old)
        if status['status'] == 'ready':
            return None
        if old.get('daily_check') == status:
            return agent.view(old)
        record = deepcopy(old);record['step'] += 1
        record['daily_check'] = check(record)
        return store(domain.original, op, record, first['expiry'])
    return worker._tx(bound, transaction)


def answer(worker, bound, op, bridge, expected_step, selection):
    def transaction(domain):
        first = agent.capture(worker, domain, op, bridge)
        old = first['previous']
        if old is None or old['step'] != expected_step or first['must_hold']:
            raise StaleReview('안내를 다시 불러와 주세요.')
        current = old.get('daily_check') or {}
        if current.get('status') != 'awaiting_user' or current != check(old):
            raise ValueError('Original active Daily question required')
        q = current['questions'][0]
        if (type(selection) is not dict or set(selection) != {'question_id','turn_index','choice_id'}
                or type(selection['turn_index']) is not int or selection['turn_index'] != old['step']
                or selection['question_id'] != q['id'] or selection['choice_id'] not in CHOICES):
            raise ValueError('Active Daily choice required')
        record = deepcopy(old);record['step'] += 1
        values = record['output']['state']['values'];key=q['id'];value=selection['choice_id']
        values['doc']['afa_review']['history'].append([key,value])
        slot={'variable_id':FIELD,'state':'unknown' if value=='unknown' else 'known',
              'value':None if value=='unknown' else value,'source':'user_report','confirmed_by_user':True}
        values['ios_projection']['confirmed_observations'][key]=slot
        values['ios_pending_answers'].pop(key,None)
        reports=values['user_context']['current_reports']
        reports[:]=[r for r in reports if r.get('fact_id')!=key]
        reports.append({'fact_id':key,'field':FIELD,'scope':key.split('|')[0],
                        'state':slot['state'],'value':slot['value'],'source':'user_report','reused':False,'recorded_at':None})
        record.setdefault('daily_answers',[]).append({'question_id':key,'choice_id':value,'received_at':domain.original.now.isoformat()})
        record['daily_check']=( {'status':'held','message':'확인되지 않은 제품 사용이 남아 있어 오늘의 안내와 루틴 변경을 보류해요. 확인 후 다시 진행해 주세요.','questions':[]}
                               if value=='unknown' else check(record))
        return store(domain.original, op, record, first['expiry'])
    return worker._tx(bound, transaction)
