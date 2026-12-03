"""Explicit approval of an in-memory preview baseline. No AWS/DB/model dependencies."""
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RoutineChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    row_id: str = Field(min_length=1, max_length=120)
    product_id: str | None = Field(default=None, min_length=1, max_length=160)
    schedule: Literal['morning','evening','both'] | None = None
    frequency: str | None = Field(default=None, max_length=32)
    action: Literal['keep','update','pause','add','remove']

    @field_validator('frequency')
    @classmethod
    def valid_frequency(cls, value):
        if value is not None and value not in {'regular','occasional','unknown',*(str(v) for v in range(8))}:
            raise ValueError('Unsupported frequency; no free-text instructions')
        return value


class RoutinePatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(min_length=1,max_length=120)
    expected_revision: int = Field(strict=True, ge=0)
    approved_changes: list[RoutineChange] = Field(min_length=1,max_length=24)


class RoutineApproval(RoutinePatch):
    explicit_user_approval: Literal[True]

    @field_validator('explicit_user_approval', mode='before')
    @classmethod
    def explicit_boolean(cls, value):
        if value is not True:
            raise ValueError('Explicit boolean approval required')
        return value


class ApprovalConflict(ValueError):
    pass


def baseline(session):
    if session.doc.get('preview_routine_baseline') is not None:
        return deepcopy(session.doc['preview_routine_baseline'])
    catalog = session.bridge.engine.catalog
    ios_rows = {r['row_id']:r for r in (session.user_context or {}).get('selected_routine',[])}
    return [{
        'row_id':r['id'],'product_id':r['product_id'],
        'product_version':session.doc.get('product_versions',{}).get(r['product_id'],'unknown'),
        'name':catalog.get(r['product_id'],{}).get('name',r['product_id']),
        'schedule':r['schedule'],'site':r['site'],
        'frequency':(ios_rows.get(r['id'],{}).get('frequency') or {}).get('raw_value') or r['frequency'],
        'order':r.get('order'),'paused':False,
    } for r in session.doc['rows']]


def revision(session):
    raw = session.doc.get('preview_routine_revision', (session.user_context or {}).get('portfolio_revision',0))
    return raw if type(raw) is int and raw >= 0 else 0


def completed_session(hub, request_id):
    session = hub._sessions.get(request_id)
    if (session is None or session.last_response_status != 'completed'
            or session.last_solution_status != 'completed'
            or (session.last_afa_result or {}).get('question') is not None):
        raise ApprovalConflict('completed_session_required')
    return session


def preview_patch(session, payload: RoutinePatch, *, catalog=None):
    current_revision=revision(session)
    if payload.expected_revision != current_revision:
        raise ApprovalConflict('revision_conflict')
    before=baseline(session);after=deepcopy(before);diff=[];seen=set()
    for change in payload.approved_changes:
        if change.row_id in seen:raise ValueError('Duplicate row changes')
        seen.add(change.row_id)
        old=next((r for r in after if r['row_id']==change.row_id),None)
        if change.action=='add':
            product=(catalog or {}).get(change.product_id)
            if old is not None or product is None or change.schedule is None or change.frequency is None:
                raise ValueError('Add requires a new row and server-catalog product, schedule and frequency')
            if any(r['product_id']==change.product_id for r in after):raise ValueError('Duplicate product')
            new={'row_id':change.row_id,'product_id':change.product_id,'product_version':product['version'],
                 'name':product['name'],'schedule':change.schedule,'frequency':change.frequency,
                 'site':'unknown','order':None,'paused':False}
            after.append(new)
        else:
            if old is None or change.product_id is not None and change.product_id != old['product_id']:
                raise ValueError('Unknown row or mismatched product')
            new=deepcopy(old)
            if change.action=='update':
                if change.schedule is not None:new['schedule']=change.schedule
                if change.frequency is not None:new['frequency']=change.frequency
                new['paused']=False
            else:
                if change.schedule is not None and change.schedule != old['schedule'] or change.frequency is not None and change.frequency != old['frequency']:
                    raise ValueError('Only update may change schedule/frequency')
                if change.action=='pause':new['paused']=True
                if change.action=='remove':new=None
            after=[new if r['row_id']==change.row_id else r for r in after]
            after=[r for r in after if r is not None]
        diff.append({'action':change.action,'row_id':change.row_id,'before':deepcopy(old),'after':deepcopy(new)})
    if len(after)>12:raise ValueError('Preview supports at most twelve routine rows')
    return {'previous_revision':current_revision,'next_revision':current_revision+1,
            'routine_diff':diff,'updated_routine':after,
            'aws_handoff_payload':{'schema':'ppopy-preview-routine-patch-v1','request_id':payload.request_id,
                'expected_revision':current_revision,'explicit_user_approval':True,
                'changes':[{'action':d['action'],'row_id':d['row_id'],
                            'before':d['before'],'after':d['after']} for d in diff]}}


def apply_approval(session, payload, *, catalog=None):
    result=preview_patch(session,payload,catalog=catalog)
    # Mutation occurs only after every change has validated. No await between CAS and apply.
    session.doc['preview_routine_baseline']=deepcopy(result['updated_routine'])
    session.doc['preview_routine_revision']=result['next_revision']
    return {'mode':'development_preview','production_enabled':False,'requires_approval':True,
            'saved':False,'persisted_to_db':False,'preview_applied':True,**result}
