"""Authenticated, immutable questionnaire turns for the candidate member app."""
import json
import re
from uuid import UUID
from dataclasses import dataclass

from ..app_quota_operation import _issue_server_quota_operation_context
from ..config_loader import load
from ..app_request_timing import measured
from ..miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding
from . import action_review, dialogue, member_completion as completion
from .app_bridge import canonical,digest
from .onboarding import CONTEXT
from .member_afa_v5 import UnavailablePinnedContract


class InvalidChoice(ValueError):
    pass


class StaleReview(ValueError):
    pass


def _binding(ctx,op,step=None,*,selection=False):
    namespace=['kb-choice-session-v1' if step is None else 'kb-choice-turn-v1',ctx.account,ctx.consent,op.operation_ref]
    if selection:
        namespace[0]="kb-choice-selection-v1"
    if step is not None:
        namespace.append(step)
    return _issue_server_loop_record_binding(scope='admission',record_ref='sha256:'+digest(namespace),
        kind=load('miray_closed_loop_admission')['purpose'],references=(op.operation_ref,))


def review_for_request(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-f0-9-]{36}',value):
        raise ValueError('UUID4 correlation required')
    u=UUID(value)
    if u.version!=4 or str(u)!=value:
        raise ValueError('UUID4 correlation required')
    return _issue_server_quota_operation_context('sha256:'+digest(['kb-choice-start-v1',value]),'routine_review')


def _read(ctx,b):
    return json.loads(ctx.read(binding=b))


def _has(ctx,b):
    return bool(ctx._metadata_many([b.record_ref]))


def _append(ctx,b,payload,expiry=None):
    ctx.append(binding=b,plaintext=canonical(payload).encode(),existing_expires_at=expiry)


def edited_draft(bridge,ctx,p,envelope=None):
    if envelope is None:envelope=completion._portfolio(ctx)
    from zoneinfo import ZoneInfo
    d=bridge.from_portfolio(envelope,date_key=ctx.now.astimezone(ZoneInfo('Asia/Seoul')).date().isoformat())
    if d.get('planning_date') is not None and p.get('planning_date')!=d['planning_date']:
        raise StaleReview('날짜가 바뀌었어요. 오늘 루틴을 다시 확인해 주세요.')
    if (d['portfolio_revision']!=p['portfolio_revision'] or d['portfolio_fingerprint']!=p['portfolio_hash']
            or d['catalog_sha256']!=p['catalog_hash']):
        raise StaleReview('등록 제품이 바뀌었어요. 현재 루틴을 다시 확인해 주세요.')
    if not d['rows']:raise InvalidChoice('등록할 제품을 먼저 선택해 주세요.')
    changes=p['edits']
    row_ids={r['id'] for r in d['rows']}
    if not isinstance(changes,dict) or len(changes)>len(row_ids)*6+1:raise InvalidChoice('Invalid visible edits')
    for path in changes:
        parts=path.split('.')
        if path=='morning_water_only':continue
        if not (len(parts)==3 and parts[1] in row_ids and
                ((parts[0]=='rows' and parts[2] in ('schedule','frequency','order','site')) or
                 (parts[0]=='period_orders' and parts[2] in ('morning','evening')))):
            raise InvalidChoice('Only visible routine edits are accepted')
    try:
        visible={k:v for k,v in changes.items() if not k.startswith('period_orders.')}
        orders={k:v for k,v in changes.items() if k.startswith('period_orders.')}
        for group in (visible,orders):
            if group:d=bridge.edit(d,group)
        bridge.validate(d)
        return d
    except (ValueError,TypeError,KeyError) as exc:
        raise InvalidChoice('현재 화면에 표시된 선택지를 확인해 주세요.') from exc


def _confirmed(bridge,ctx,p,envelope):
    d=edited_draft(bridge,ctx,p,envelope)
    context=p['context']
    if hasattr(bridge,'confirm_verified_member_context'):
        try:
            return bridge.confirm_verified_member_context(d,context,ctx)
        except (ValueError,KeyError,TypeError) as exc:
            raise InvalidChoice('현재 가입 정보와 루틴을 확인해 주세요.') from exc
    if hasattr(bridge,'confirm_member_context'):
        try:
            return bridge.confirm_member_context(d,context)
        except (ValueError,KeyError,TypeError) as exc:
            raise InvalidChoice('KB 점검 대상 범위를 먼저 확인해 주세요.') from exc
    if not isinstance(context,dict) or set(context)!=set(CONTEXT) or any(v not in CONTEXT[k] for k,v in context.items()):
        raise InvalidChoice('Exact context choices required')
    return bridge.edit(bridge.confirm(d),{'context.'+k:v for k,v in context.items()})


@measured("assess")
def _assess(bridge,doc,model,turn=None,editing=False):
    if "afa_review" in doc:
        from . import member_afa
        return member_afa.assess(bridge,doc,explanation_provider=getattr(model,'explanation_provider',None))
    base=bridge.evaluate(doc)
    card=action_review.presentation(doc,base,editing)
    if card:return action_review.attach(base,card)
    return dialogue.evaluate(bridge,doc,model,turn,choice_only=True)


def _presentation(ctx,op,bridge,stored):
    sub=completion.replay_submission(ctx,op,bridge,stored['admitted'])
    return _turn_view(op,stored,json.loads(sub.encoded))


def _turn_view(op,stored,display):
    return {'operation_ref':op.operation_ref,'step':stored['step'],'status':'ready',
            'display':display,'answer_controls':stored['answer_controls'],'action_controls':stored.get('action_controls')}


def _save_turn(ctx,review,step,request_hash,result,*,bridge=None,editorial_version=None,source_root=None):
    root=_binding(ctx,completion.operation_for_review(ctx,review))
    expiry=ctx.original_deadline(root)
    sub=completion.prepare(ctx,review,result,original_expiry=expiry,
                           bridge=bridge,editorial_version=editorial_version)
    answers=result.get('answer_controls',[])
    if editorial_version is not None and "afa_display" not in result:
        from .member_editorial import answer_controls
        answers=answer_controls(result,bridge,editorial_version)
    controls=[{'path':q['path'],'options':q['options'],'labels':q.get('labels',{}),'text':q['text'],
               'current':q['current']} for q in answers if q.get('options')]
    card=result.get('action_review')
    action_controls={k:card[k] for k in ('editing','can_revise','allow_change')} if card else None
    stored={'action_controls':action_controls,'step':step,'request_hash':request_hash,'admitted':json.loads(completion._commitment(sub)),
            'answer_controls':controls}
    if source_root is not None and 'portfolio_stamp' in source_root and 'afa_display' in result:
        replay = stored['admitted']['replay']
        doc = replay['input']
        history = doc['afa_review']['history']
        if _afa_input(source_root, history) == doc:
            stored['afa_turn_v1'] = {'history': history, 'input_hash': digest(doc)}
            del replay['input']
    _append(ctx,_binding(ctx,sub.operation,step),stored,expiry)
    view=_turn_view(sub.operation,stored,json.loads(sub.encoded))
    ctx._delivery_views.add(canonical(view))
    return view


def _root(ctx,op):
    root=_read(ctx,_binding(ctx,op))
    if root['schema']!='kb-choice-start-v1':raise ValueError('Original KB workflow required')
    from .member_context import validate_sources
    validate_sources(ctx, root['doc'].get('afa_review', {}).get('memory', {}).get('sources', []))
    return root


def _afa_input(root, history):
    doc = root['doc']
    return {**doc, 'afa_review': {**doc['afa_review'], 'history': history}}


def _read_turn(ctx, op, step, root):
    stored = _read(ctx, _binding(ctx, op, step))
    if 'afa_turn_v1' in stored:
        delta = stored['afa_turn_v1']
        replay = stored['admitted']['replay']
        doc = _afa_input(root, delta['history'])
        if 'input' in replay or digest(doc) != delta['input_hash']:
            raise ValueError('Original AFA turn input required')
        replay['input'] = doc
    return stored


def _latest(ctx,op):
    return _turn_snapshot(ctx,op)[0]


def _turn_snapshot(ctx,op,*extra):
    # Exponential probes in a single metadata query. Revision zero may still
    # be absent after loss of the reservation ACK.
    indices=[0]+[1<<n for n in range(31)]
    bindings={_binding(ctx,op,i).record_ref:i for i in indices}
    entries={r['record_ref']:r for r in ctx._metadata_many([*bindings,*(b.record_ref for b in extra)])}
    turns=bindings.keys() & entries.keys()
    if not turns:return -1,entries
    low=max(bindings[ref] for ref in turns)
    high=max(1,2*low)
    while high-low>1:
        middle=(low+high)//2
        if _has(ctx,_binding(ctx,op,middle)):low=middle
        else:high=middle
    return low,entries


def _new_afa_version(ctx):
    """Select only new owner QA rounds; no network or change to pinned turns."""
    rollout=load('afa_v5_rollout')
    if (set(rollout)!={'version','owner_review_grant_id','member_version'}
            or rollout['version']!='afa-v5-owner-validation-v1'
            or rollout['member_version']!='member-whole-afa-v10'):
        raise ValueError('Exact AFA owner validation policy required')
    grant=rollout['owner_review_grant_id']
    if grant is None:
        return None
    if not isinstance(grant,str) or not re.fullmatch(r'owner-ui-review-[0-9]{8}-v[1-9][0-9]*',grant):
        raise ValueError('Existing owner review grant required')
    from ..app_owner_review_allowance import owner_review_access
    access=owner_review_access(ctx.account,'routine_review',ctx.now)
    return 'member-whole-afa-v16' if access and access['grant_id']==grant else None


@measured("work")
def start(worker,bridge,model,auth,p,*,editorial_version=None,on_delivery=None):
    if editorial_version is not None:
        from .member_editorial import validate_version
        validate_version(bridge,editorial_version)
    review=review_for_request(p['request_id'])
    request_hash=digest(p)
    def admit(domain):
        ctx=domain.original
        op=completion.operation_for_review(ctx,review)
        b=_binding(ctx,op)
        if _has(ctx,b):
            root=_root(ctx,op)
            if root['request_hash']!=request_hash:raise StaleReview('서로 다른 점검 요청이에요.')
        else:
            envelope, stamp = completion._portfolio_snapshot(ctx)
            context_expiry = None
            if p['command']=='start_afa':
                from . import member_afa
                context=p['context']
                if not isinstance(context,dict):raise InvalidChoice('Invalid routine context')
                confirmed_context={**context,'concern':'other'} if context.get('concern')=='recent_breakout' else context
                doc=_confirmed(bridge,ctx,{**p,'context':confirmed_context},envelope)
                member_afa.begin(doc,ctx.now,context.get('concern'),policy_version=_new_afa_version(ctx),bridge=bridge)
                from .recommendation_plan import enable_new_review
                enable_new_review(doc['afa_review'])
                from .field_context import enable as enable_context
                enable_context(doc, envelope)
                from .member_context import collect
                context_expiry = collect(domain, doc)
            else:
                doc=_confirmed(bridge,ctx,p,envelope)
            from .behavior_guidance import VERSION
            doc['behavior_guidance_version']=VERSION
            _discard_unsaved_previous(worker,ctx,op)
            root={'schema':'kb-choice-start-v1','request_hash':request_hash,'review':review.operation_ref,'doc':doc,'portfolio_stamp':stamp}
            if editorial_version is not None:
                root['editorial_version']=editorial_version
            # Check allowance before persisting a new questionnaire.
            if not completion.has_review_capacity(worker,ctx,auth['participant']):
                return op,None,None,'quota_unavailable'
            _append(ctx,b,root,context_expiry)
        return op,(ctx.account,ctx.consent),root,worker._status(domain,op)
    op,authority,root,status=worker._tx(auth,admit)
    if status=='quota_unavailable':return {'status':status}
    if status is None:
        r=completion.reserve_review(worker,auth['participant'],op,*authority,root['doc']['portfolio_revision'])
        if r['status'] in ('limit_reached','in_progress'):return {'status':'quota_unavailable'}
        if r['status'] not in ('reserved','completed'):raise StaleReview('점검 상태가 바뀌었어요.')
    return _first_turn(worker,bridge,model,auth,op,authority,on_delivery=on_delivery)


def _first_turn(worker,bridge,model,auth,op,authority,*,on_delivery=None):
    return _advance(worker,bridge,model,auth,op,0,None,authority=authority,on_delivery=on_delivery)


@measured("work")
def recover_start(worker,bridge,model,auth,op):
    # Explicit continuation after a separate read. Use only the original
    # encrypted draft and original reservation identity.
    def inspect(domain):
        ctx=domain.original
        root=_root(ctx,op)
        review=_issue_server_quota_operation_context(root['review'],'routine_review')
        if completion.operation_for_review(ctx,review).operation_ref!=op.operation_ref:
            raise PermissionError('Original KB review required')
        return (ctx.account,ctx.consent),root['doc']['portfolio_revision'],worker._status(domain,op)
    authority,revision,status=worker._tx(auth,inspect)
    if status is None:
        receipt=completion.reserve_review(worker,auth['participant'],op,*authority,revision)
        if receipt['status'] in ('in_progress','limit_reached'):return {'status':'quota_unavailable'}
    return _first_turn(worker,bridge,model,auth,op,authority)



def _apply_answer(bridge,current,display,p):
    doc=current['admitted']['replay']['input']
    editing=current['admitted']['replay']['editing']
    turn=None
    kind=p['command']
    if kind=='answer':
        q=next((q for q in display['questions']+current['answer_controls'] if q['path']==p['path']),None)
        if not q or p['value'] not in q['options']:raise InvalidChoice('Select a displayed answer')
        if 'afa_review' in doc:
            from . import member_afa
            doc=member_afa.edit(bridge,doc,q['path'],p['value'])
        else:
            doc=bridge.edit(doc,{q['path']:p['value']})
        turn={'status':'applied','target':q['path'],'interpretation':{'value':p['value']}}
    else:
        if 'afa_review' in doc:raise InvalidChoice('Select a displayed AFA answer')
        card=action_review.presentation(doc,bridge.evaluate(doc),editing)
        if not card:raise InvalidChoice('No current action review')
        if kind=='change_intent' and card['kind']=='pair':
            editing=True
        elif kind=='safety_answer' and (card['question'] or card['can_revise']) and p['value'] in ('yes','no','skip'):
            doc.setdefault('action_review_answers',{})[card['key']]=p['value']
            bridge.event(doc,'action_review_answers.'+card['key'],None,p['value'])
        else:raise InvalidChoice('No open action question')
    return doc,turn,editing


@dataclass
class Assessment:
    authority:tuple
    doc:dict
    turn:dict|None
    editing:bool
    claim:dict
    root:dict


def _portfolio_current(ctx,root,*,already_locked=False):
    ctx._member_portfolio_root=root
    if 'portfolio_stamp' in root:
        if not already_locked:
            completion._lock_portfolio(ctx)
        return ctx.query(completion.PORTFOLIO_STAMP, {'account':ctx.account}) == root['portfolio_stamp']
    # In-flight reviews created by previous builds only have the normalized hash.
    portfolio=completion._portfolio(ctx)
    doc=root['doc']
    return portfolio['revision']==doc['portfolio_revision'] and digest(portfolio['portfolio'])==doc['portfolio_fingerprint']


def _pending_status(op,step):
    return {'status':'selection_pending','operation_ref':op.operation_ref,'pending_step':step}


def _scope_confirmation_required(bridge, doc, op):
    if hasattr(bridge,'supports_member_document') and not bridge.supports_member_document(doc):
        return {'status':'scope_confirmation_required','operation_ref':op.operation_ref}
    return None


def _restart_required(op, step):
    return {'status':'policy_restart_required','operation_ref':op.operation_ref,'step':step,
            'message':'이 점검의 이전 실행 버전은 현재 이어갈 수 없어요. 이전 점검을 종료한 뒤 현재 루틴으로 새로 시작해 주세요. 저장한 결과는 점검 기록에서 볼 수 있어요.'}


def _pending_save_status(op, step, record):
    value={'status':'save_pending','operation_ref':op.operation_ref,'step':step}
    review=record.get('replay',{}).get('input',{}).get('afa_review',{})
    if review.get('version') in ('member-whole-afa-v10','member-whole-afa-v12','member-whole-afa-v14','member-whole-afa-v16') and review.get('policy_snapshot'):
        if review["version"] in ("member-whole-afa-v14", "member-whole-afa-v16"):
            from ..dev_afa.review_questions_adapter import contract
        elif review["version"] == "member-whole-afa-v12":
            from ..dev_afa.clarity_adapter import contract
        else:
            from ..dev_afa.v5_adapter import contract
        # Static contract comparison only: no answer replay or plan calculation
        # on a pending read. Accepted saves must never become cancellable.
        current=contract({'groups':[], 'precaution_care':review['version']=='member-whole-afa-v16'},review['policy_snapshot'])
        if any(review.get('contract',{}).get(k)!=v for k,v in current.items() if k!='judges'):
            value['reason']='pinned_runtime_required'
    return value


def _view(worker,domain,bridge,op,expected_view=None):
    ctx=domain.original
    original=_binding(ctx,op);admission=completion._admission(ctx,op)
    step,entries=_turn_snapshot(ctx,op,original,admission)
    if original.record_ref not in entries:return {'status':'not_started','operation_ref':op.operation_ref}
    root=_root(ctx,op)
    status=worker._status(domain,op)
    if status=='cancelled':return {'status':'cancelled','operation_ref':op.operation_ref}
    completed=status=='completed'
    if not completed:
        scope_status = _scope_confirmation_required(bridge, root['doc'], op)
        if scope_status:return scope_status
        if admission.record_ref in entries:
            return _pending_save_status(op,step,_read(ctx,admission))
        if not _portfolio_current(ctx,root):
            return {'status':'requires_new_draft' if status is None else 'portfolio_changed','operation_ref':op.operation_ref}
        pending=_binding(ctx,op,step+1,selection=True)
        if _has(ctx,pending):
            _read(ctx,pending)
            return _pending_status(op,step+1)
    if step<0:return {'status':'start_unconfirmed','operation_ref':op.operation_ref}
    turn = _read_turn(ctx,op,step,root)
    display = expected_view.get('display') if expected_view else None
    # Only the server's own response in this request can take this path.
    # Bind both input and output to the freshly authorized immutable turn.
    if ('afa_turn_v1' in turn and isinstance(display, dict)
            and display.get('input_hash') == turn['afa_turn_v1']['input_hash']
            and digest(display) == turn['admitted']['result_digest']):
        result = _turn_view(op,turn,display)
    else:
        try:
            result=_presentation(ctx,op,bridge,turn)
        except UnavailablePinnedContract:
            if not completed:
                return _restart_required(op,step)
            # Read the original encrypted result and admission digest. Never
            # reinterpret an old completed v10 with the newly installed code.
            saved=completion.read_in_transaction(worker,domain,op)
            result=_turn_view(op,turn,saved['result'])
    if completed:result['status']='completed'
    return result


def _check_recommendation_basis(bridge,result):
    """Run under the original live transaction, after latest turn/portfolio checks.

    No DB cache replaces authority. The result uses the claim's confirmed input;
    the claim/turn CAS above rejects edits and cancellation during inference.
    """
    if 'recommendation_contract' not in result.get('input',{}).get('afa_review',{}):
        return
    from .field_context import validate as validate_context
    validate_context(result['input'])
    from .recommendation_plan import validate_binding, policy
    validate_binding(result['input']['afa_review'])
    bridge.validate(result['input'])
    display=json.loads(result['afa_display'])
    plan=display['recommendation_plan']
    p=policy()
    if (plan['basis']['input']!=digest(result['input']) or plan['basis']['kb']!=bridge.engine.legacy.sha
            or plan['basis']['reviewed_basis']!=digest([p['basis_revision'],p['withdrawn_evidence_refs'],p['reviewed_basis_conflicts']])
            or plan['basis']['sources']!=digest(bridge.engine.legacy.sources)
            or plan['basis']['catalog']!=(bridge.catalog_hash if hasattr(bridge,'catalog_hash') else digest(bridge.engine.catalog))):
        raise StaleReview('안내 근거가 바뀌었어요. 현재 정보로 다시 확인해 주세요.')


def _advance(worker,bridge,model,auth,op,step,command,*,authority=None,recover=False,on_delivery=None):
    # Claim before inference. A lost claim ACK prevents dispatch. An explicit
    # continuation of a claim uses KB policy and never repeats the model call.
    def claim(domain,*,persist_selection=True):
        ctx=domain.original
        root=_root(ctx,op)
        binding=_binding(ctx,op,step,selection=True)
        admission=completion._admission(ctx,op);original=_binding(ctx,op)
        latest,entries=_turn_snapshot(ctx,op,binding,admission,original)
        if latest>=step:
            if step>0 and (latest!=step or (not recover and
                    _read(ctx,_binding(ctx,op,step))['request_hash']!=digest(command))):
                raise StaleReview('더 최근 답변이 있어요.')
            return _view(worker,domain,bridge,op)
        status=worker._status(domain,op)
        if status=='cancelled':
            return {'status':'cancelled','operation_ref':op.operation_ref}
        scope_status = _scope_confirmation_required(bridge, root['doc'], op)
        if scope_status:return scope_status
        if latest!=step-1 or status!='reserved' or admission.record_ref in entries:
            raise StaleReview('현재 진행 중인 점검을 확인해 주세요.')
        if not _portfolio_current(ctx,root):raise StaleReview('등록 제품이 바뀌었어요.')
        pending=_read(ctx,binding) if binding.record_ref in entries else None
        if recover and pending is None:raise StaleReview('접수된 질문 선택이 없어요.')
        request=pending['command'] if recover else command
        if pending and pending['command']!=request:raise StaleReview('먼저 접수된 답변이 있어요.')
        if pending and not recover:return _pending_status(op,step)
        doc,turn,editing=root['doc'],None,False
        if step:
            current=_read_turn(ctx,op,step-1,root)
            try:
                display=_presentation(ctx,op,bridge,current)['display']
            except UnavailablePinnedContract:
                return _restart_required(op,step-1)
            doc,turn,editing=_apply_answer(bridge,current,display,request)
        bridge.validate(doc)
        data={'command':request,'input_hash':digest([doc,turn,editing]),
              'request_hash':digest(request) if step else root['request_hash']}
        if pending:
            if pending!=data:raise StaleReview('점검 기준이 바뀌었어요.')
        elif persist_selection:
            deadline=entries[original.record_ref]['delete_after']
            _append(ctx,binding,data,deadline)
        return Assessment((ctx.account,ctx.consent),doc,turn,editing,data,root)

    def publish(domain,work,result):
        ctx=domain.original
        root=_root(ctx,op)
        if not _portfolio_current(ctx,root):raise StaleReview('등록 제품이 바뀌었어요.')
        if _read(ctx,_binding(ctx,op,step,selection=True))!=work.claim:
            raise StaleReview('선택 요청이 바뀌었어요.')
        admission=completion._admission(ctx,op)
        latest,entries=_turn_snapshot(ctx,op,admission)
        if latest==step:return _view(worker,domain,bridge,op)
        if latest!=step-1 or worker._status(domain,op)!='reserved' or admission.record_ref in entries:
            raise StaleReview('점검 상태가 바뀌었어요.')
        _check_recommendation_basis(bridge,result)
        review=_issue_server_quota_operation_context(root['review'],'routine_review')
        return _save_turn(ctx,review,step,work.claim['request_hash'],result,
                          bridge=bridge,editorial_version=root.get('editorial_version'))
    if type(model) is dialogue.CodePolicyChoice and not recover:
        # Exact local policy only: no external side effect requires a committed
        # selection receipt. The claim checks and immutable turn append share
        # the original account/history locks. Old pending selections still
        # require explicit recovery. Model transports never enter this branch.
        def local_turn(domain):
            work=claim(domain,persist_selection=False)
            if not isinstance(work,Assessment):return work
            result=_assess(bridge,work.doc,model,work.turn,work.editing)
            ctx=domain.original
            # The local policy performs no external I/O. claim already checked
            # the reserved/latest state under the original account/history lock.
            # Retain the portfolio stamp check and final fresh record authority;
            # another status lookup cannot add a concurrent writer here.
            root=work.root
            if not _portfolio_current(ctx,root,already_locked=True):
                raise StaleReview('등록 제품이 바뀌었어요.')
            _check_recommendation_basis(bridge,result)
            review=_issue_server_quota_operation_context(root['review'],'routine_review')
            return _save_turn(ctx,review,step,work.claim['request_hash'],result,
                              bridge=bridge,editorial_version=root.get('editorial_version'),source_root=root)
        def deliver_local_turn(domain):
            result=local_turn(domain)
            if on_delivery is not None:on_delivery(domain,result)
            return result
        return worker._tx(auth,deliver_local_turn,authority)

    work=worker._tx(auth,claim,authority)
    if not isinstance(work,Assessment):return work
    worker.domain.records._database.release_before_inference()
    # The next authorization opens a fresh auth transaction.
    result=_assess(bridge,work.doc,None if recover else model,work.turn,work.editing)
    if recover:
        # This records the source of the accepted choice. Whether the earlier
        # claimant reached inference cannot be concluded from a missing reply.
        if 'agent' in result:result['agent']['mode']='explicit_kb_recovery'
    return worker._tx(auth,lambda domain:publish(domain,work,result),work.authority)


@measured("work")
def answer(worker,bridge,model,auth,p,*,on_delivery=None):
    op=_issue_server_quota_operation_context(p['operation_ref'],'routine_review')
    step=p['step']
    if type(step) is not int or not 0<=step<2**31-1:raise InvalidChoice('Invalid turn')
    return _advance(worker,bridge,model,auth,op,step+1,p,on_delivery=on_delivery)


@measured("work")
def recover_selection(worker,bridge,auth,op,step):
    return _advance(worker,bridge,None,auth,op,step,None,recover=True)


def state(worker,bridge,auth,op):
    return worker._tx(auth,lambda d:_view(worker,d,bridge,op))


@measured("work")
def finish(worker,bridge,auth,p,*,_http_release=False,on_delivery=None):
    op=_issue_server_quota_operation_context(p['operation_ref'],'routine_review')
    def seal(domain):
        ctx=domain.original
        root=_root(ctx,op)
        requested = p['step']
        if type(requested) is not int or not 0 <= requested < 2**31:
            raise StaleReview('최신 점검을 먼저 확인해 주세요.')
        next_claim = _binding(ctx,op,requested+1,selection=True)
        b = completion._admission(ctx,op)
        step, entries = _turn_snapshot(ctx,op,next_claim,b)
        if step != requested:raise StaleReview('최신 점검을 먼저 확인해 주세요.')
        if next_claim.record_ref in entries:
            raise StaleReview('먼저 접수된 답변을 확인해 주세요.')
        stored=_read_turn(ctx,op,step,root)
        try:
            sub=completion.replay_submission(ctx,op,bridge,stored['admitted'])
        except UnavailablePinnedContract:
            if worker._status(domain,op)=='completed':
                return None,completion.read_in_transaction(worker,domain,op)
            if b.record_ref in entries:
                return None,_pending_save_status(op,step,_read(ctx,b))
            return None,_restart_required(op,step)
        display=json.loads(sub.encoded)
        card=display.get('action_review')
        if display['questions']:
            raise InvalidChoice('현재 질문에 답하거나 건너뛰어 주세요.')
        if card and card['kind']=='eye' and card['question']:
            raise InvalidChoice('안전 질문에 답하거나 건너뛰어 주세요.')
        status=worker._status(domain,op)
        if b.record_ref in entries:
            if ctx.read(binding=b) != completion._commitment(sub):
                raise ValueError('Original review differs; this operation cannot be reused')
        else:
            if not _portfolio_current(ctx,root):raise StaleReview('등록 제품이 바뀌었어요.')
            if status!='reserved':raise StaleReview('점검 예약이 변경됐어요.')
            ctx.append(binding=b,plaintext=completion._commitment(sub),existing_expires_at=sub.original_expiry)
        if _http_release:
            # No external calculation remains. Admission, result, settlement
            # and the HTTP delivery proof share the original transaction.
            completion.settle_in_transaction(worker,domain,sub)
            response={'status':'completed','result':json.loads(sub.encoded)}
            ctx._delivery_views.add(canonical(response))
            if on_delivery is not None:
                on_delivery(domain,response)
        return sub,status
    submission,status=worker._tx(auth,seal)
    if submission is None:
        return status
    if _http_release:
        return {'status':'completed','result':json.loads(submission.encoded)}
    return completion.finish(worker,**auth,submission=submission,
                             _sealed_status=status,_http_release=_http_release)


@measured("work")
def cancel(worker,auth,op):
    def discard(domain):
        ctx=domain.original
        _root(ctx,op)
        if _has(ctx,completion._admission(ctx,op)):
            raise StaleReview('저장이 접수된 점검이에요.')
        notices,history_notice=worker._completion_notices()
        rows=ctx.query("""SELECT service.cancel_kb_choice_review(:account,CAST(:participant AS uuid),
            :consent,:op,:store,:notice,:terms,:general,:sensitive) AS cancelled""",
            dict(account=ctx.account,participant=ctx.participant,consent=ctx.consent,op=op.operation_ref,
                 store=ctx.store.digest,notice=history_notice,terms=notices['service_terms']['version'],
                 general=notices['general_personal_information']['version'],sensitive=notices['sensitive_information']['version']))
        if rows!=[{'cancelled':True}]:raise StaleReview('진행 중인 점검을 확인해 주세요.')
        return {'status':'cancelled','operation_ref':op.operation_ref}
    return worker._tx(auth,discard)


def active_in_transaction(ctx, *, pending_saves_only=False):
    # Only reservations with a live KB session receipt belong to this UI.
    projection = '''SELECT q.operation_ref,q.created_at AS started_at,
        EXISTS(SELECT 1 FROM care_sensitive.app_history_record a
          JOIN care_sensitive.app_loop_envelope_record ae ON ae.record_ref=a.record_ref
          WHERE a.record_ref=('sha256:'||encode(sha256(convert_to(
            '["kb-choice-admission-v1","'||q.account_ref||'","'||r.consent_ref||'","'||q.operation_ref||'"]',
            'UTF8')),'hex')) AND a.account_ref=q.account_ref AND a.consent_ref=r.consent_ref
          AND a.category='questionnaire' AND ae.scope='admission' AND ae.kind='miray_original_loop_entry_admission'
          AND ae.store_contract_sha256=:store AND ((a.state='ACTIVE' AND a.delete_after IS NULL) OR
            (a.state='PENDING_DELETE' AND a.delete_after>clock_timestamp()))) AS save_pending
        FROM service.app_quota_usage q
        JOIN care_sensitive.app_history_record r ON r.record_ref=('sha256:'||encode(sha256(convert_to(
            '["kb-choice-session-v1","'||q.account_ref||'","'||r.consent_ref||'","'||q.operation_ref||'"]',
            'UTF8')),'hex')) AND r.account_ref=q.account_ref
        JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)
        WHERE q.feature='routine_review' AND q.status='reserved' AND q.account_ref=:account
          AND r.consent_ref=:consent AND r.category='questionnaire' AND e.scope='admission'
          AND e.kind='miray_original_loop_entry_admission' AND e.store_contract_sha256=:store
          AND ((r.state='ACTIVE' AND r.delete_after IS NULL) OR (r.state='PENDING_DELETE' AND r.delete_after>clock_timestamp()))
        '''
    predicate = 'WHERE save_pending' if pending_saves_only else ''
    rows = ctx.query(f'''SELECT operation_ref,started_at::text AS started_at,save_pending
        FROM ({projection}) active_reviews {predicate}
        ORDER BY active_reviews.started_at DESC,operation_ref DESC LIMIT 20''',
        dict(account=ctx.account,consent=ctx.consent,store=ctx.store.digest))
    return {'records':rows}


def _discard_unsaved_previous(worker,ctx,current):
    """Starting a new review abandons only prior unsaved reservations.

    A committed save admission is excluded. The existing DB cancellation helper
    rechecks account, consent, notices and quota under its own locks. No record
    payloads are removed and no completed result can be overwritten.
    """
    previous=[r['operation_ref'] for r in active_in_transaction(ctx)['records']
              if r['operation_ref']!=current.operation_ref and not r['save_pending']]
    if not previous:return
    notices,history_notice=worker._completion_notices()
    rows=ctx.query('''SELECT x.operation_ref,service.cancel_kb_choice_review(:account,
        CAST(:participant AS uuid),:consent,x.operation_ref,:store,:notice,:terms,:general,:sensitive) AS cancelled
        FROM jsonb_array_elements_text(CAST(:operations AS jsonb)) AS x(operation_ref)
        ORDER BY x.operation_ref''',dict(account=ctx.account,participant=ctx.participant,
        consent=ctx.consent,operations=canonical(previous),store=ctx.store.digest,notice=history_notice,
        terms=notices['service_terms']['version'],general=notices['general_personal_information']['version'],
        sensitive=notices['sensitive_information']['version']))
    if len(rows)!=len(previous) or {r['operation_ref'] for r in rows}!=set(previous) or any(r['cancelled'] is not True for r in rows):
        raise StaleReview('이전 미완료 점검의 종료를 확인하지 못했어요.')

def active(worker,auth):
    return worker._tx(auth,lambda domain:active_in_transaction(domain.original))
