from test_member_agent_http import enabled, stub, local_endpoint, postgres17, public_member, public_vault, scoped_case, review, worker
from test_kb_member_completion import body
from copy import deepcopy
import pytest
pytestmark=pytest.mark.usefixtures('postgres17')

def setup(local_endpoint,monkeypatch):
    from skin_engine.kb_preview import member_agent,member_slm_request
    h,bridge,request,op=enabled(local_endpoint,monkeypatch)
    monkeypatch.setattr(member_slm_request,'from_saved_result',lambda r:{'mode':'solution'})
    calls=[]
    def invoke(packet):
        calls.append(deepcopy(packet))
        if packet['action']=='daily':
            assert all(v=='ordinary' for _,v in packet['state']['values']['doc']['afa_review']['history'])
            return {'daily':{'recommendation':{'status':'completed','message':'합성 Daily','questions':[]},'timeline':[]}}
        value=stub(packet)
        rows=[{'id':r['row_id'],'product_id':r['product_id'],'schedule':r['schedule']} for r in value['proposal']['routine']]
        value['state'].update(catalog=deepcopy(packet['catalog']),values={'doc':{'rows':rows,'afa_review':{'history':[]}},'ios_projection':{'confirmed_observations':{}},'ios_pending_answers':{},'user_context':{'current_reports':[]}})
        return value
    monkeypatch.setattr(member_agent,'invoke',invoke)
    result=body(request('intake',dict(command='agent_turn',operation_ref=op,expected_step=-1,selection=None)))
    def command(name,**kw):return request('intake',dict(command=name,operation_ref=op,**kw))
    return request,command,result,calls


def test_scoped_answers_are_saved_without_model_and_require_new_daily_before_approval(local_endpoint,monkeypatch):
    request,command,solution,calls=setup(local_endpoint,monkeypatch)
    result=body(command('agent_daily',expected_step=solution['step']))
    assert result['daily_check']['status']=='awaiting_user' and len(calls)==1
    row=solution['proposal']['routine'][0]
    patch={'approved_changes':[{'action':'pause','row_id':row['row_id']}]}
    assert command('agent_proposal',**patch)['statusCode']==409
    while result['daily_check']['status']=='awaiting_user':
        q=result['daily_check']['questions'][0]
        selected={'question_id':q['id'],'turn_index':q['turn_index'],'choice_id':'ordinary'}
        bad={**selected,'question_id':'forged-scope|context.product_discomfort'}
        assert command('agent_daily_answer',expected_step=result['step'],selection=bad)['statusCode']==422
        old=result['step'];result=body(command('agent_daily_answer',expected_step=old,selection=selected))
        assert command('agent_daily_answer',expected_step=old,selection=selected)['statusCode']==409
    assert result['daily_check']['status']=='ready' and len(calls)==1
    assert command('agent_proposal',**patch)['statusCode']==409
    done=body(command('agent_daily',expected_step=result['step']))
    assert done['daily']['recommendation']['status']=='completed' and 'daily_check' not in done and len(calls)==2
    assert command('agent_proposal',**patch)['statusCode']==200
    assert solution['step']==0 and 'daily_check' not in solution


@pytest.mark.parametrize('choice',['exception','unknown'])
def test_discomfort_or_unknown_holds_approval_without_model(local_endpoint,monkeypatch,choice):
    _,command,solution,calls=setup(local_endpoint,monkeypatch)
    pending=body(command('agent_daily',expected_step=0));q=pending['daily_check']['questions'][0]
    result=body(command('agent_daily_answer',expected_step=pending['step'],selection={'question_id':q['id'],'turn_index':q['turn_index'],'choice_id':choice}))
    assert result['daily_check']['status']=='held' and not result['daily_check']['questions'] and len(calls)==1
    assert command('agent_proposal',approved_changes=[{'action':'pause','row_id':solution['proposal']['routine'][0]['row_id']}])['statusCode']==409
