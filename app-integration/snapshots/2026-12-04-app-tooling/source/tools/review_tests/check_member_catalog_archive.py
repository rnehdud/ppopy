"""Offline test of the assembled member search, portfolio, AFA and saved-result boundaries."""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import hashlib
import json
import sys
import cryptography  # Host wheel supplies native bindings for this macOS smoke run.

with TemporaryDirectory() as folder:
    root = Path(folder)
    with ZipFile(sys.argv[1]) as z:
        z.extractall(root)
    sys.path.insert(0,folder)
    from skin_engine.app_public_source_manifest import verify_public_source_manifest
    raw = (root/'public-source-manifest.json').read_bytes()
    verify_public_source_manifest(root,raw,expected_sha256=hashlib.sha256(raw).hexdigest())
    from skin_engine.kb_preview import member_afa, member_result
    from skin_engine.kb_preview.member_editorial import package_version
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge, SignupScopedReleaseBridge
    from skin_engine import member_sheet_catalog as sheets
    from skin_engine.dev_afa.breakout import label_facts
    from skin_engine.app_routine_portfolio import validate_portfolio
    assert Path(sheets.__file__).is_relative_to(root)
    bridge = sheets.connect(ReleaseCatalogBridge.from_package_resources(root))
    published = sheets.connect(SignupScopedReleaseBridge.from_package_resources(root))
    package_version(published,root)
    assert len(bridge.engine.catalog)==1977
    sheet, _ = sheets.catalog()
    wire_data = json.loads(sheets.RESOURCE.read_bytes())
    status = Counter()
    for pid,p in bridge.engine.catalog.items():
        item = dict(id=pid, name=p['name'], brand=p['brand'], option='', frequency='7', match_source='catalog',
                    evidence_status=p['evidence_status'], source_url=None, provenance_hash=None,depletion_status='not_tracking')
        envelope = {'revision':1,'portfolio':validate_portfolio(dict(version='1.2.0',products=[item],periods={'am':[pid],'pm':[]}))}
        draft = bridge.from_portfolio(envelope,date_key='2026-11-18')
        assert draft['product_versions']=={pid:p['version']}
        bridge.validate(bridge.confirm(draft))
        if pid not in sheet:
            continue
        r=wire_data[pid]
        assert p['version']==r['version']
        assert (p['ingredient_disclosure'] or {}).get('text')==(r['text'] if r['status']=='usable' else None)
        if r['status']!='usable':
            assert not p['facts'] and not label_facts(p)[1]
        status[r['status']]+=1
    now=datetime(2026,11,18,tzinfo=timezone.utc)
    for state in status:
        p=next(r for r in sheet.values() if r['formula_status']==state and
               (state!='usable' or 'product.fragrance' in r['facts']))
        pid=p['id']
        search=bridge.search(p['name'])
        assert pid in [c['product_id'] for c in search['candidates']],p['name']
        item.update(id=pid,name=p['name'],brand=p['brand'],evidence_status='review_required')
        env=dict(revision=1,portfolio=validate_portfolio(dict(version='1.2.0',products=[item],periods={'am':[pid],'pm':[]})))
        doc=bridge.from_portfolio(env,date_key='2026-11-18')
        assert bridge.portfolio_product_id({**item,'provenance_hash':'bad'}).startswith('TEMP-')
        assert bridge.portfolio_product_id({**item,'id':pid+'0'}).startswith('TEMP-')
        doc=bridge.edit(bridge.confirm(doc),{'context.discomfort':'none','context.concern':'other','context.goal':'review'})
        member_afa.begin(doc,now,'recent_breakout')
        for key,val in [('safety','ordinary'),('breakout_focus','new'),('breakout_product','other'),
                        ('breakout_catalog','s'+p['version'][:16])]:
            turn=member_afa.assess(bridge,doc)
            q,=turn['questions']
            assert q['path']==key and val in q['options']
            assert len(json.dumps(q).encode())<262144
            doc=member_afa.edit(bridge,doc,key,val)
        final=member_afa.assess(bridge,doc)
        if final['questions']:
            q,=final['questions']
            doc=member_afa.edit(bridge,doc,q['path'],'skipped')
            final=member_afa.assess(bridge,doc)
        display=json.loads(final['afa_display'])
        assert not display['questions'] and display['product_versions']=={pid:p['version']}
        evidence=display['afa_evidence']
        assert any(e['fields'].get('product')==pid and e['fields'].get('version')==p['version'] for e in evidence)==(state=='usable')
        assert ('selected_fragrance_label' in [a['action_id'] for a in display['behavior_guidance']['actions']])==(state=='usable')
        assert member_result.display_bytes(member_result.stored_bytes(final['afa_display'])) == final['afa_display']
        print(state, p['name'], len(evidence),'actions')
    print(dict(status), 'indexed and portfolio version bindings:',len(bridge.engine.catalog))
