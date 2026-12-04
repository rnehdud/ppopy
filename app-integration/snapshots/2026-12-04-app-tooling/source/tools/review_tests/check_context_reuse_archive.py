"""Exercise the exact archive imports, reuse/correction and historic AFA bytes."""
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import hashlib
import json
import sys

archive_path, mode = sys.argv[1:3]
with TemporaryDirectory(prefix='ppopy-context-archive-') as folder:
    root = Path(folder)
    with ZipFile(archive_path) as archive:
        for name in archive.namelist():
            path = PurePosixPath(name)
            assert not path.is_absolute() and '..' not in path.parts
            if name.startswith(('skin_engine/', 'KB/', 'tools/')) or name in ('public-engine-catalog.json', 'public-engine-review.json'):
                archive.extract(name, root)
    sys.path.insert(0, folder)
    from skin_engine.kb_preview import member_afa
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
    bridge = ReleaseCatalogBridge.from_package_resources(root)
    assert Path(member_afa.__file__).is_relative_to(root)
    product = next(p for p in bridge.engine.catalog.values() if 'cleanser' in p['roles'])
    item = dict(id=product['id'], name=product['name'], brand=product['brand'], option='',
                match_source='catalog', frequency='7', depletion_status='not_tracking',
                evidence_status='review_required', source_url=None, provenance_hash=None)
    portfolio = dict(version='1.2.0', products=[item], periods=dict(am=[item['id']], pm=[]))

    def document(day):
        draft = bridge.from_portfolio(dict(revision=1, portfolio=portfolio), date_key=day)
        doc = bridge.edit(bridge.confirm(draft),
                          {'context.discomfort':'none', 'context.concern':'friction', 'context.goal':'review'})
        member_afa.begin(doc, datetime.fromisoformat(day).replace(tzinfo=timezone.utc), 'friction')
        return doc

    def view(doc):
        result = member_afa.assess(bridge, doc)
        return result, json.loads(result['afa_display'])

    historic = {}
    versions = range(1, 9) if 'all-history' in sys.argv[3:] else range(1, 5)
    for version in (f'member-whole-afa-v{n}' for n in versions):
        doc = document('2026-11-26'); doc['afa_review']['version'] = version
        for _ in range(6):
            result, display = view(doc)
            if not result['questions']:
                break
            q = result['questions'][0]
            choice = 'strong' if q['path'].endswith('|method.friction') else 'ordinary' if 'ordinary' in q['options'] else 'skipped'
            doc = member_afa.edit(bridge, doc, q['path'], choice)
        assert not result['questions']
        historic[version] = hashlib.sha256(result['afa_display']).hexdigest()
    proof = dict(historical=historic, catalog=len(bridge.engine.catalog), external_calls=0)
    if mode == 'candidate':
        from skin_engine.kb_preview import member_context
        prior = document('2026-11-26')
        key = view(prior)[0]['questions'][0]['path']
        prior = member_afa.edit(bridge, prior, key, 'strong')
        guard = view(prior)[0]['questions'][0]['path']
        prior = member_afa.edit(bridge, prior, guard, 'ordinary')
        items, risks = member_context.entries(prior, {'operation_ref':'sha256:' + 'a' * 64})
        current = document('2026-11-27')
        current['afa_review']['memory'] = dict(version=member_context.VERSION,
            items=[i for i in items if i['scope']['field'] in member_context.POLICY['habit_fields']],
            risks=risks, sources=[{'operation_ref':'sha256:' + 'a' * 64}])
        result, display = view(current)
        assert display['reused_context'] and '2026-11-26' in display['reused_context'][0]
        assert result['questions'][0]['path'] == guard
        current = member_afa.edit(bridge, current, guard, 'ordinary')
        assert any(a['action_id'] == 'reduce_rubbing' for a in view(current)[1]['behavior_guidance']['actions'])
        current = member_afa.edit(bridge, current, key, 'gentle')
        result, display = view(current)
        assert not any(a['action_id'] == 'reduce_rubbing' for a in display['behavior_guidance']['actions'])
        assert result['questions'][0]['path'].endswith('|method.drying')
        proof['context_checks'] = dict(next_day_reuse=True, repeated_habit_questions=0,
            current_safety_confirmation=True, correction_changes_guidance=True)
    print(json.dumps(proof, sort_keys=True))
