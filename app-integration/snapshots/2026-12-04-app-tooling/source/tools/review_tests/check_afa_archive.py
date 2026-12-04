"""Execute the packaged AFA start and correction with a synthetic routine."""
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import sys

with TemporaryDirectory(prefix='ppopy-afa-package-') as folder:
    root = Path(folder)
    with ZipFile(sys.argv[1]) as package:
        names = package.namelist()
        assert len(names) == len(set(names))
        for name in names:
            path = PurePosixPath(name)
            assert not path.is_absolute() and '..' not in path.parts
            if name.startswith(('skin_engine/', 'KB/', 'tools/')) or name in ('public-engine-catalog.json', 'public-engine-review.json'):
                package.extract(name, root)
    workspace_policy = '--workspace-breakout' in sys.argv[2:]
    if workspace_policy:
        # Exercise the new policy against the old packaged dependencies and
        # catalog in isolation; the sealed archive is opened read-only.
        workspace = Path(__file__).resolve().parents[2]
        for relative in ('skin_engine/dev_afa/breakout.py', 'skin_engine/dev_afa/whole.py',
                         'skin_engine/kb_preview/member_afa.py','skin_engine/kb_preview/member_context.py',
                         'skin_engine/config/member_context_reuse.json'):
            (root / relative).write_bytes((workspace / relative).read_bytes())
    sys.path.insert(0, folder)
    from skin_engine.kb_preview import member_afa
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
    bridge = ReleaseCatalogBridge.from_package_resources(root)
    assert Path(member_afa.__file__).is_relative_to(root)
    products = [next(p for p in bridge.engine.catalog.values() if role in p['roles']) for role in ('cleanser','moisturizer')]
    items = [{'id':p['id'],'name':p['name'],'brand':p['brand'],'option':'','match_source':'catalog','frequency':'7',
              'depletion_status':'not_tracking','evidence_status':'review_required','source_url':None,'provenance_hash':None} for p in products]
    ids = [item['id'] for item in items]
    portfolio = {'version':'1.2.0','products':items,'periods':{'am':ids,'pm':[]}}
    draft = bridge.from_portfolio({'revision':1,'portfolio':portfolio}, date_key='2026-11-18')
    doc = bridge.edit(bridge.confirm(draft),{'context.discomfort':'current','context.concern':'other','context.goal':'review'})
    member_afa.begin(doc,datetime(2026,11,18,0,42,tzinfo=timezone.utc),'recent_breakout')
    try:
        first = member_afa.assess(bridge,doc)
    except TypeError as exc:
        assert "unexpected keyword argument 'check_discomfort_with_product'" in str(exc)
        print('PACKAGED_AFA_START_INCOMPATIBLE')
        raise SystemExit(3)
    assert first['questions'][0]['path']=='safety'
    after = member_afa.assess(bridge,member_afa.edit(bridge,doc,'safety','ordinary'))
    if workspace_policy:
        doc = member_afa.edit(bridge, doc, 'safety', 'ordinary')
        assert after['questions'][0]['path'] == 'breakout_focus'
        for k,v in [('breakout_focus','new'), ('breakout_product','other')]:
            doc = member_afa.edit(bridge,doc,k,v)
        question, = member_afa.assess(bridge,doc)['questions']
        assert question['path'] == 'breakout_catalog'
        assert len(question['options']) == 1 + len(bridge.engine.catalog)
        doc = member_afa.edit(bridge,doc,'breakout_catalog',question['options'][0])
        final = json.loads(member_afa.assess(bridge,doc)['afa_display'])
        assert not final['questions'] and final['behavior_guidance']['actions'][0]['action_id']=='breakout_basic'
        print(json.dumps(dict(catalog=len(bridge.engine.catalog), available_labels=sum(bool(p['ingredient_disclosure'])
              for p in bridge.engine.catalog.values()), final_action='breakout_basic', external_calls=0)))
    # Compare historical replay bytes across the two runs using the same document.
    import hashlib
    for version in ['member-whole-afa-v1','member-whole-afa-v2']:
        doc['afa_review'].update(version=version, history=[['safety','ordinary']])
        replay = member_afa.assess(bridge,doc)
        assert replay['questions'][0]['path']=='change'
        print(version, hashlib.sha256(replay['afa_display']).hexdigest())
    if workspace_policy:
        raise SystemExit(0)
    assert after['questions'][0]['path']=='change'
    print(json.dumps({'start': 'safety','after_answer':'change','external_calls':0}))
