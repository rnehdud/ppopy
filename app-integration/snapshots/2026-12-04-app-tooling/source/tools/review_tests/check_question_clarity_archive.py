"""Run exact deployed/candidate sources with synthetic inputs; no network/account."""
import sys,json,hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from datetime import datetime,timezone

archive_path=sys.argv[1]
with TemporaryDirectory(prefix='ppopy-clarity-') as folder:
    root=Path(folder)
    with ZipFile(archive_path) as z:
        for name in z.namelist():
            if name.startswith(('skin_engine/','KB/','tools/')) or name in ('public-engine-catalog.json','public-engine-review.json'):
                z.extract(name,root)
    sys.path.insert(0,folder)
    from skin_engine.kb_preview import member_afa
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
    b=ReleaseCatalogBridge.from_package_resources(root)
    product=next(p for p in b.engine.catalog.values() if 'cleanser' in p['roles'])
    def document(version, product=product):
        item=dict(id=product['id'],name=product['name'],brand=product.get('brand',''),option='',match_source='catalog',frequency='7',depletion_status='not_tracking',evidence_status='review_required',source_url=None,provenance_hash=None)
        port=dict(version='1.2.0',products=[item],periods=dict(am=[item['id']],pm=[]))
        doc=b.edit(b.confirm(b.from_portfolio(dict(revision=1,portfolio=port),date_key='2026-11-30')),{'context.discomfort':'none','context.concern':'friction','context.goal':'review'})
        member_afa.begin(doc,datetime(2026,11,30,tzinfo=timezone.utc),'friction',policy_version=member_afa.VERSION)
        doc['afa_review']['version']=version
        return doc
    history={}
    for n in range(1,11):
        doc=document('member-whole-afa-v'+str(n))
        for _ in range(24):
            result=member_afa.assess(b,doc);doc=result['input']
            if not result['questions']:break
            q=result['questions'][0]
            answer='ordinary' if 'ordinary' in q['options'] else 'strong' if q['path'].endswith('|method.friction') else 'skipped'
            doc=member_afa.edit(b,doc,q['path'],answer)
        assert not result['questions']
        history[str(n)]=hashlib.sha256(result['afa_display']).hexdigest()
    proof=dict(historical=history,implementation=b.implementation_fingerprint(),catalog=len(b.engine.catalog))
    if hasattr(member_afa,'CLARITY_ADAPTIVE_VERSION'):
        moisturizer=next(p for p in b.engine.catalog.values() if '1025 독도 로션' in p['name'] and '400' in p['name'])
        doc=document(member_afa.CLARITY_ADAPTIVE_VERSION,moisturizer)
        doc=b.edit(doc,{'context.concern':'unknown'})
        seen=[]
        for _ in range(24):
            result=member_afa.assess(b,doc);doc=result['input']
            if not result['questions']:break
            q=result['questions'][0];seen.append(q)
            assert '개인 지시상' not in q['text'] and '둘 다 없어요' not in q['labels'].values()
            bank={'moisturizing.after_wash_delay':'until_completely_dry','skin.dryness':'persistent','moisturizing.comfort':'comfortable','dose.proxy_amount':'according_to_label'}
            answer='ordinary' if 'ordinary' in q['options'] else bank.get(q['path'].split('|')[-1],'skipped')
            assert answer in q['options'],q
            doc=member_afa.edit(b,doc,q['path'],answer)
        assert any(q['path'].endswith('|context.product_discomfort') for q in seen)
        assert any(q['path'].endswith('|context.product_instructions') for q in seen)
        from skin_engine.kb_preview.member_afa_public import display_view
        public=display_view(json.loads(result['afa_display']))
        assert 'afa_v5' not in public and 'afa_status' in public
        proof['screenshot_product_questions']=seen
        proof['v12_public_projection']=True
    print(json.dumps(proof,ensure_ascii=False,sort_keys=True))
