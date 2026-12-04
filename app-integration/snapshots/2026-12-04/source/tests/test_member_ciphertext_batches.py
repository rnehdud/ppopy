"""Chunked records keep row bounds, fresh authority and exact plaintext."""
from collections import Counter
from pathlib import Path
import ast
import json
import os
import zipfile
import pytest
from test_app_public_loop_store import public_vault,binding,public_member
from test_kb_atomic_code_policy import postgres17
from skin_engine import miray_closed_loop_envelope_store_test as records

pytestmark=pytest.mark.usefixtures('postgres17')


@pytest.mark.parametrize('fault',['chunk','authority','ack'])
def test_fused_chunk_fault_never_returns_plaintext(public_vault,monkeypatch,fault):
    h=public_vault;b=binding('admission','batched-large');payload=b'x'*50000
    assert h.run(lambda ctx,_:ctx.append(binding=b,plaintext=payload),transaction_scoped=True)['statusCode']==200
    execute=h.rds.execute_statement;seen=[];unwrapped=len(h.kms.calls)
    def changed(**kw):
        result=execute(**kw)
        if records.live_query_sql(records.CIPHERTEXT_CHUNKS_SQL) in kw['sql']:
            seen.append(len(h.rds.calls))
            if fault=='ack':raise TimeoutError('synthetic chunk ACK loss')
            rows=json.loads(result['formattedRecords'])
            for row in rows:
                if row['snapshot_kind']!='member':continue
                member=json.loads(row['snapshot_row'])
                value=json.loads(member['payload'])
                if fault=='chunk' and member['part']=='record':value['chunk_offset']+=1
                if fault=='authority' and member['part']=='authority':value['age_gate']='denied'
                member['payload']=json.dumps(value);row['snapshot_row']=json.dumps(member)
            result={**result,'formattedRecords':json.dumps(rows)}
        return result
    monkeypatch.setattr(h.rds,'execute_statement',changed)
    output=[]
    response=h.run(lambda ctx,_:(output.append(ctx.read(binding=b)) or {'read':True}),mode='read',transaction_scoped=True)
    assert response['statusCode']!=200 and seen and not output and len(h.kms.calls)==unwrapped
    if fault=='ack':assert seen==[len(h.rds.calls)]


def test_large_record_roundtrip_profile(public_vault,monkeypatch):
    h=public_vault;b=binding('admission','batch-profile')
    payload=b'x'*records.load('miray_closed_loop_admission')['max_plaintext_bytes']
    assert h.run(lambda ctx,_:ctx.append(binding=b,plaintext=payload),transaction_scoped=True)['statusCode']==200
    profile=[]
    def read(label):
        offset=len(h.rds.calls);output=[];kms=len(h.kms.calls)
        response=h.run(lambda ctx,_:(output.append(ctx.read(binding=b)) or {'read':True}),mode='read',transaction_scoped=True)
        assert response['statusCode']==200,h.errors
        assert output==[payload]
        calls=h.rds.calls[offset:]
        profile.append(dict(label=label,db_calls=len(calls),methods=dict(Counter(m for m,_ in calls)),
            kms_calls=len(h.kms.calls)-kms,chunks=sum('generate_series' in kw.get('sql','') for _,kw in calls)))
    baseline=os.environ.get('MEMBER_DB_BASELINE_ZIP')
    if baseline:
        with zipfile.ZipFile(baseline) as z:
            tree=ast.parse(z.read('skin_engine/miray_closed_loop_envelope_store_test.py'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='_Transaction')
        method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_read_ciphertext')
        namespace=dict(vars(records))
        exec(compile(ast.Module(body=[method],type_ignores=[]),'recorded-baseline','exec'),namespace)
        with monkeypatch.context() as patch:
            patch.setattr(records._Transaction,'_read_ciphertext',namespace['_read_ciphertext'])
            read('before')
    read('after')
    if baseline:
        assert profile[0]['db_calls']-profile[1]['db_calls']==2*profile[1]['chunks']
        assert profile[0]['kms_calls']==profile[1]['kms_calls']
    target=os.environ.get('MEMBER_DB_CHUNK_PROFILE')
    if target:Path(target).write_text(json.dumps(profile,indent=2)+'\n')
