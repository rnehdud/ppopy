"""Offline candidate for storing a KB result in the existing protected member vault.

Called inside a consent-checked transaction with a server evaluation. No public
handler or admission is registered here. A quota reservation must be integrated
by the request worker before exposing save to a member.
"""
import json
import zlib

from ..app_quota_operation import require_server_quota_operation_context
from ..config_loader import load
from ..miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding
from .app_bridge import canonical, digest

SCHEMA = 'poppy-kb-choice-result-v1'
PLAN_SCHEMA = 'poppy-kb-choice-plan-result-v1'


def review_summary(doc, display):
    """A display projection stored inside the existing encrypted result only."""
    concern = {'none':'특별한 고민 없음','dryness':'건조함','friction':'문지름','pilling':'밀림',
               'recent_breakout':'최근 트러블','other':'그 밖의 고민','unknown':'고민 미확인','skipped':'고민 건너뜀'}
    sessions={s for r in doc.get('rows',[]) for s in ({'both':['morning','evening'],'morning':['morning'],'evening':['evening']}.get(r['schedule'],[]))}
    routine='·'.join(label for key,label in [('morning','아침'),('evening','저녁')] if key in sessions) or '저장 당시 루틴'
    actions=display.get('behavior_guidance',{}).get('actions',[])
    result=next((a['action'] for a in actions if a.get('bucket')=='adjust'),None)
    if result is None:
        result=next(iter(display.get('behavior_guidance',{}).get('unresolved_concerns',[])),None)
    if result is None:
        result=next((g['text'] for g in display.get('guidance',[])), '저장한 안내 확인')
    current_concern = 'recent_breakout' if doc.get('afa_review',{}).get('recent_change_concern') else doc.get('context',{}).get('concern')
    if current_concern == 'friction' and doc.get('afa_review', {}).get('version') == 'member-whole-afa-v5':
        concern['friction'] = '세안 방법'
    return dict(concern=concern.get(current_concern,'고민 미확인'),routine=routine,result=result[:400])


def snapshot(result):
    doc = result['input']
    if (result.get('evaluation_kind') != 'kb_routine' or result['confirmation_required']
            or result['input_hash'] != digest(doc) or not doc.get('catalog_sha256')):
        raise ValueError('Confirmed catalog-bound KB result required')
    agent = result['agent']
    action = result.get('action_review')
    card_rows = []
    for r in result['results']:
        card_rows.append({'card':r['card_id'], 'title':r.get('title'), 'version':r['rule_version'], 'status':r['comparison_status'],
                          'scope':r['scope'], 'text':r['text'], 'sources':[s['id'] for s in r['sources']],
                          'source_details':[{k:s[k] for k in ('id','title','url') if k in s}
                                            for s in r['sources']]})
    body = {
        'schema':SCHEMA, 'input_hash':result['input_hash'], 'revision':doc['revision'],
        'kb_sha256':result['kb_sha256'], 'policy':result['policy_version'],
        'implementation':result['implementation_fingerprint'], 'catalog_sha256':doc['catalog_sha256'],
        'product_versions':doc['product_versions'],
        'uses':[{k:u.get(k) for k in ('id','product_id','session','site','temporary_name')}
                for u in result['engine_input']['uses']],
        'guidance':result['guidance'], 'cards':card_rows,
        'action_review':{k:action[k] for k in ('kind','scope','title','body','question','answer','message')} if action else None,
        'questions':[{k:q[k] for k in ('path','text','options','labels') if k in q} for q in result['questions']],
        'selection':{'mode':agent['mode'],'action':agent['choice']['action'],
                     'model_revision':(agent.get('model_identity') or {}).get('revision'),
                     'model_called':agent['actual_llm_called'], 'validated':agent.get('actual_llm_validated',False)},
    }
    if 'kb_version' in result:
        body['kb_version'] = result['kb_version']
    if 'population_confirmation' in doc:
        body['population_confirmation'] = doc['population_confirmation']
    if 'behavior_guidance_version' in doc:
        from .behavior_guidance import version,project,VERSION
        body['behavior_guidance']={'version':version(doc),'actions':project(result)}
        if version(doc)==VERSION and doc['context'].get('discomfort')=='current':
            body['behavior_guidance']['unresolved_concerns']=['말씀하신 피부 불편감이 나아졌는지는 이 점검에서 확인하지 못했어요.']
    if not result.get('_historical_summary_absent'):
        body['review_summary']=review_summary(doc,body)
    data = canonical(body).encode()
    stored_bytes(data)  # Check capacity before starting a quota reservation.
    return data


_COMPRESSED = b'KBZ1\0'


def stored_bytes(data):
    limit=load('app_routine_result')['max_plaintext_bytes']
    if len(data)<=limit:
        return data
    if len(data)>load('app_public_loop_worker_review')['max_input_bytes']:
        raise ValueError('KB display exceeds the bounded decoding size')
    wire=_COMPRESSED+zlib.compress(data)
    if len(wire)>limit:
        raise ValueError('KB result exceeds the existing protected record limit')
    return wire


def display_bytes(wire):
    if len(wire)>load('app_routine_result')['max_plaintext_bytes']:
        raise ValueError('KB record exceeds its envelope')
    if not wire.startswith(_COMPRESSED):
        return wire
    limit=load('app_public_loop_worker_review')['max_input_bytes']
    stream=zlib.decompressobj()
    data=stream.decompress(wire[len(_COMPRESSED):],limit+1)
    if len(data)>limit or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError('Invalid compressed KB snapshot')
    return data


def binding(ctx, operation):
    operation = require_server_quota_operation_context(operation)
    if operation.feature != 'routine_review':
        raise ValueError('Routine review operation required')
    operation_ref = operation.operation_ref
    ref='sha256:'+digest([SCHEMA,ctx.account,ctx.consent,operation_ref])
    return _issue_server_loop_record_binding(scope='routine_result',record_ref=ref,
            kind=load('app_routine_result')['purpose'],references=(operation_ref,))


def read(ctx, operation):
    data=json.loads(display_bytes(ctx.read(binding=binding(ctx,operation))))
    if data.get('schema') not in (SCHEMA, PLAN_SCHEMA):
        raise ValueError('Unexpected persisted KB result schema')
    from .member_context import validate_sources
    validate_sources(ctx, data.get('context_sources', []))
    return data


def save(ctx, operation, result, *, original_expiry):
    data=stored_bytes(snapshot(result))
    b=binding(ctx,operation)
    existing=ctx.query('SELECT record_ref FROM care_sensitive.app_history_record '
                       'WHERE record_ref=:ref AND account_ref=:account AND consent_ref=:consent',
                       {'ref':b.record_ref,'account':ctx.account,'consent':ctx.consent})
    if existing:
        if ctx.read(binding=b)!=data:
            raise ValueError('This operation already saved a different result')
        return {'record_ref':b.record_ref,'already_saved':True}
    return ctx.append(binding=b,plaintext=data,existing_expires_at=original_expiry)
