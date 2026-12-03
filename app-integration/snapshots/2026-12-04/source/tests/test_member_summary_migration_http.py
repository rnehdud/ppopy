import pytest
from test_kb_atomic_code_policy import local_endpoint, scoped_case, postgres17
from test_kb_member_population_scope import review, worker, public_vault, public_member
from test_member_summary_projection import completed, projection_refs
from test_kb_member_completion import body
from skin_engine.kb_preview import member_summary
pytestmark=pytest.mark.usefixtures('postgres17')
def test_authenticated_bounded_migration(local_endpoint,monkeypatch):
 h,_,_,request=local_endpoint
 with monkeypatch.context() as p:
  p.setattr(member_summary,'save',lambda *a,**k:None)
  op,saved=completed(local_endpoint)
 refs=projection_refs(h,op)
 before=h.db.execute('SELECT payload_ciphertext,first_collected_at,delete_after FROM care_sensitive.app_history_record WHERE record_ref=%s',(refs['result'],)).fetchone()
 first=body(request('intake',{'command':'backfill_summaries','before':None}))
 assert first==dict(created=1,examined=1,next_cursor=None)
 assert body(request('intake',{'command':'backfill_summaries','before':None}))==dict(created=0,examined=1,next_cursor=None)
 assert h.db.execute('SELECT payload_ciphertext,first_collected_at,delete_after FROM care_sensitive.app_history_record WHERE record_ref=%s',(refs['result'],)).fetchone()==before
 assert body(request('read',dict(command='read',operation_ref=op.operation_ref)))==saved
 assert body(request('read',dict(command='list_summaries')))['records'][0]['summary']==saved['result']['review_summary']
 assert request('intake',{'command':'backfill_summaries','before':{'account':'other'}})['statusCode']==400
 assert request('read',{'command':'backfill_summaries','before':None})['statusCode']==400
