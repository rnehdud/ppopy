from copy import deepcopy
import json
import pytest
from skin_engine.app_mirror_saved_display import project

SUMMARY={'records':[{'collected_at':'2026-12-03T12:00:00Z','operation_ref':'private-operation',
 'summary':{'concern':'private-concern','routine':'저장 당시 루틴','result':'기존 안내'}}]}
AGENT={'response':{'status':'completed','message':'### 핵심 안내\n확인해 주세요. [ref:private-id]','questions':[{'private':'answer'}]},
 'proposal':{'private':'product-id'},'daily':{'recommendation':{'status':'completed','message':'오늘 안내'},
 'timeline':[{'slot':'morning','title':'아침','summary':'부드럽게','time_label':'아침','private':'event-id'}]}}

def test_minimized_saved_model_text_and_timeline_no_generation():
 result=project(SUMMARY,AGENT);wire=json.dumps(result,ensure_ascii=False)
 assert result['status']=='saved' and result['daily']['timeline'][0]['title']=='아침'
 assert 'private' not in wire and 'questions' not in wire and 'proposal' not in wire
 assert result['collected_at']==SUMMARY['records'][0]['collected_at']

@pytest.mark.parametrize('target',['solution','daily','daily_check'])
def test_hold_suppresses_other_recommendations(target):
 agent=deepcopy(AGENT)
 if target=='solution':agent['response']['status']='held'
 elif target=='daily':agent['daily']['recommendation']['status']='held'
 else:agent['daily_check']={'status':'awaiting_user','message':'앱에서 확인해 주세요'}
 value=project(SUMMARY,agent)
 assert value['status']=='held' and value['routine']==value['result']==''
 if target=='solution':assert value['daily'] is None
 else:assert value['solution'] is None and value['daily']['timeline']==[]

def test_empty_legacy_and_invalid_do_not_fabricate():
 assert project({'records':[]})['status']=='empty'
 assert project({'records':[{}]})['status']=='summary_unavailable'
 with pytest.raises(ValueError):project({'records':[{},{}]})
 bad=deepcopy(AGENT);bad['response']['message']='x'*16001
 with pytest.raises(ValueError):project(SUMMARY,bad)
