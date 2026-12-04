"""Pinned public catalog import; preserves published owner entries, adds REVIEW rows.

Runs in CloudShell with the existing catalog-operator secret. Never reads user data
or creates credentials. Immutable rows and the head change commit atomically.
"""
from pathlib import Path
import copy,gzip,hashlib,json,sys,time

REGION='ap-northeast-2'
ACCOUNT='000000000000'
EXPECTED_HEAD='b25076b738c021421a446cac371dca0e7ada1ffe321551df0a763c5c39d0e5b1'

def encoded(v):
    return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()

def digest(v):
    return hashlib.sha256(encoded(v)).hexdigest()

def chunks(rows,limit=350_000):
    batch=[];size=2
    for row in rows:
        n=len(encoded(row))+1
        if n>3_000_000:raise ValueError('oversized individual revision')
        if batch and size+n>limit:
            yield batch;batch=[];size=2
        batch.append(row);size+=n
    if batch:yield batch

def prepare(out):
    from skin_engine.persistent_catalog import make_release
    from tools.publish_product_catalog import seed_release
    from skin_engine.sheet_catalog_projection import _load_source
    root=Path(__file__).resolve().parents[1]
    policy=json.loads((root/'skin_engine/config/sheet_catalog_projection.json').read_bytes())
    for name,spec in policy['sources'].items():_load_source(name,spec)
    seed=seed_release();assert seed['release_id']==EXPECTED_HEAD
    old={r['product_id']:r['entry'] for r in seed['revisions']}
    local=json.loads((root/'build/catalog.json').read_bytes())
    entries=[];unbound=[]
    for entry in local['products']:
        entry=copy.deepcopy(entry);p=entry['product'];pid=p['product_id']
        if pid in old:entry=old[pid]
        elif p.get('verified_by_owner') is True:
            # The old compiler flag is not a newly bound human attestation.
            p['imported_attestation_as_reported']={'verified_by_owner':True,'source':'local_catalog_compiler','bound_to_published_owner_ledger':False}
            p['verified_by_owner']=False
            unbound.append(pid)
        entries.append(entry)
    assert set(old)<= {e['product']['product_id'] for e in entries}
    verdicts={e['product']['product_id']:('LEGACY_OWNER' if e['product']['product_id'] in old else 'REVIEW') for e in entries}
    provenance={**seed['provenance'],'publisher':'pinned_sheet_refresh_review_v1',
                'source_snapshots':policy['sources'],'local_catalog_sha256':hashlib.sha256((root/'build/catalog.json').read_bytes()).hexdigest(),
                'new_recommendation_eligibility_granted':0,'unbound_owner_flags_preserved_as_reported':unbound}
    release=make_release({**local,'products':entries},verdicts,provenance)
    out.mkdir(parents=True,exist_ok=True)
    raw=encoded(release);(out/'release.json.gz').write_bytes(gzip.compress(raw,mtime=0))
    plan={'expected_head':EXPECTED_HEAD,'release_id':release['release_id'],'release_sha256':hashlib.sha256(raw).hexdigest(),
          'products':len(entries),'owner_preserved':len(old),'review':len(entries)-len(old),'unbound_owner_flags':len(unbound),
          'batches':len(list(chunks(release['revisions']))),'authorization':'User requested updating both PostgreSQL catalog and collected-product app JSON on 2026-11-29.'}
    (out/'database-plan.json').write_bytes(encoded(plan));print(json.dumps(plan))


def execute(folder):
    import boto3
    from botocore.config import Config
    plan=json.loads((folder/'database-plan.json').read_bytes());raw=gzip.decompress((folder/'release.json.gz').read_bytes())
    assert hashlib.sha256(raw).hexdigest()==plan['release_sha256']
    rel=json.loads(raw);assert digest({k:rel[k] for k in ('metadata','manifest','provenance')})==rel['release_id']==plan['release_id']
    for row in rel['revisions']:
        assert digest({k:v for k,v in row.items() if k!='revision_id'})==row['revision_id']
    assert rel['manifest']==[{'product_id':r['product_id'],'revision_id':r['revision_id']} for r in rel['revisions']]
    config=Config(retries={'total_max_attempts':1},connect_timeout=10,read_timeout=90)
    s=boto3.Session(region_name=REGION)
    assert s.client('sts',config=config).get_caller_identity()['Account']==ACCOUNT
    e=s.client('lambda',config=config).get_function_configuration(FunctionName='skinanalysis-test-catalog-publisher')['Environment']['Variables']
    assert e['CATALOG_PUBLISHER_AUTHORIZED']=='true'
    db=dict(resourceArn=e['DATABASE_ARN'],secretArn=e['DATABASE_SECRET_ARN'],database=e['DATABASE_NAME'])
    client=s.client('rds-data',config=config)
    tx=None;committing=False
    report={'phase':'precheck','committed':False,'outcome_unknown':False,'plan':plan,'verified_batches':0}
    def query(sql,params=None):
        kwargs={**db,'sql':sql,'formatRecordsAs':'JSON'}
        if tx:kwargs['transactionId']=tx
        if params:kwargs['parameters']=[{'name':k,'value':{'stringValue':v}} for k,v in params.items()]
        return json.loads(client.execute_statement(**kwargs).get('formattedRecords') or '[]')
    try:
        assert query('SELECT current_user AS role')==[{'role':'miray_catalog_operator'}]
        head=query('SELECT release_id FROM catalog.head WHERE singleton=true')[0]['release_id']
        assert head==plan['expected_head'],'head changed: re-audit required'
        # Compare the historical full entries in SQL before any write.
        old=[r for r in rel['revisions'] if r['verdict']=='LEGACY_OWNER']
        for batch in chunks(old):
            result=query("""SELECT count(*) AS n FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS x(product_id text,entry jsonb)
                JOIN catalog.release_item i ON i.release_id=:head AND i.product_id=x.product_id
                JOIN catalog.revision r ON r.revision_id=i.revision_id WHERE r.entry=x.entry AND r.verdict='LEGACY_OWNER'""",
                {'payload':encoded(batch).decode(),'head':head})
            assert result==[{'n':len(batch)}],'historical entries differ'
        marker=folder/'database.started';marker.open('xb').close()
        tx=client.begin_transaction(**db)['transactionId'];report['phase']='transaction'
        assert query('SELECT release_id FROM catalog.head WHERE singleton=true FOR UPDATE')[0]['release_id']==head
        query("""INSERT INTO catalog.release(release_id,metadata,manifest,provenance)
            VALUES(:id,CAST(:metadata AS jsonb),CAST(:manifest AS jsonb),CAST(:provenance AS jsonb)) ON CONFLICT DO NOTHING""",
            {'id':rel['release_id'],**{k:encoded(rel[k]).decode() for k in ('metadata','manifest','provenance')}})
        checks=[]
        for i,batch in enumerate(chunks(rel['revisions'])):
            payload=encoded(batch).decode()
            query("""INSERT INTO catalog.revision(revision_id,product_id,entry,verdict,provenance)
                SELECT revision_id,product_id,entry,verdict,provenance FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                AS x(revision_id text,product_id text,entry jsonb,verdict text,provenance jsonb) ON CONFLICT DO NOTHING""",{'payload':payload})
            query("""INSERT INTO catalog.release_item(release_id,product_id,revision_id)
                SELECT :id,product_id,revision_id FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                AS x(product_id text,revision_id text) ON CONFLICT DO NOTHING""",{'id':rel['release_id'],'payload':encoded([{'product_id':r['product_id'],'revision_id':r['revision_id']} for r in batch]).decode()})
            result=query("""SELECT count(*) AS n FROM jsonb_to_recordset(CAST(:payload AS jsonb))
                AS x(revision_id text,product_id text,entry jsonb,verdict text,provenance jsonb)
                JOIN catalog.revision r USING(revision_id)
                JOIN catalog.release_item i ON i.release_id=:id AND i.product_id=x.product_id AND i.revision_id=x.revision_id
                WHERE r.entry=x.entry AND r.product_id=x.product_id AND r.verdict=x.verdict AND r.provenance=x.provenance""",
                {'id':rel['release_id'],'payload':payload})
            assert result==[{'n':len(batch)}],'full stored revision mismatch'
            report['verified_batches']=i+1
            if i%20==0: print('VERIFIED_BATCH',i+1,flush=True)
        params={'id':rel['release_id'],**{k:encoded(rel[k]).decode() for k in ('metadata','manifest','provenance')}}
        assert query("""SELECT count(*) AS n FROM catalog.release WHERE release_id=:id
            AND metadata=CAST(:metadata AS jsonb) AND manifest=CAST(:manifest AS jsonb) AND provenance=CAST(:provenance AS jsonb)""",params)==[{'n':1}]
        assert query('SELECT count(*) AS n FROM catalog.release_item WHERE release_id=:id',{'id':rel['release_id']})==[{'n':plan['products']}]
        query('UPDATE catalog.head SET release_id=:id,changed_at=now() WHERE singleton=true',{'id':rel['release_id']})
        query("INSERT INTO catalog.publication_event(previous_release,next_release,operation) VALUES(:previous,:next,'publish')",{'previous':head,'next':rel['release_id']})
        report['phase']='commit';committing=True
        client.commit_transaction(resourceArn=db['resourceArn'],secretArn=db['secretArn'],transactionId=tx);tx=None
        report.update(committed=True,phase='readback')
        assert query('SELECT release_id FROM catalog.head WHERE singleton=true')==[{'release_id':rel['release_id']}]
        # Re-read committed rows and compare every JSON field, in bounded batches.
        for batch in chunks(rel['revisions']):
            got=query("""SELECT count(*) AS n FROM jsonb_to_recordset(CAST(:payload AS jsonb))
              AS x(revision_id text,product_id text,entry jsonb,verdict text,provenance jsonb)
              JOIN catalog.release_item i ON i.release_id=:id AND i.product_id=x.product_id AND i.revision_id=x.revision_id
              JOIN catalog.revision r ON r.revision_id=i.revision_id
              WHERE r.entry=x.entry AND r.verdict=x.verdict AND r.provenance=x.provenance AND r.product_id=x.product_id""",
              {'id':rel['release_id'],'payload':encoded(batch).decode()})
            assert got==[{'n':len(batch)}]
        report.update(phase='complete',full_field_readback_equal=True)
    except Exception as exc:
        report.update(error_type=type(exc).__name__,outcome_unknown=committing and not report['committed'])
        if tx and not committing:
            try:client.rollback_transaction(resourceArn=db['resourceArn'],secretArn=db['secretArn'],transactionId=tx);report['rolled_back']=True
            except Exception:report['rollback_unknown']=True
    finally:
        (folder/'database-receipt.json').write_bytes(encoded(report))
        print(json.dumps({'phase':report['phase'],'committed':report['committed'],'outcome_unknown':report['outcome_unknown'],'verified_batches':report['verified_batches'],'receipt_sha256':hashlib.sha256(encoded(report)).hexdigest()}))
    if report['phase']!='complete':raise SystemExit(1)

if __name__=='__main__':
    action,folder=sys.argv[1:];folder=Path(folder)
    if action=='prepare':prepare(folder)
    elif action=='execute':execute(folder)
    else:raise SystemExit('prepare or execute')
