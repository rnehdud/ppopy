"""Check source integrity and execute a synthetic member episode from the archive alone."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

SMOKE = r'''
from datetime import datetime, timezone
import json
from skin_engine.kb_preview.engine import PreviewEngine, RUNTIME
from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge, _parse_catalog
from skin_engine.kb_preview import member_afa
engine = PreviewEngine()
assert engine.kb['metadata']['version'] == '0.6.2-draft'
record = next(iter(engine.kb['dryness_concern_contract']['product_context']['reviewed_formulations'].values()))
pid = record['id']
bridge = ReleaseCatalogBridge.__new__(ReleaseCatalogBridge)
bridge._initialize(_parse_catalog(json.dumps({'products':[{'product':dict(product_id=pid,
    name=record['name'], category='cleanser', brand='synthetic-account')}]}).encode()))
bridge.engine.catalog[pid]['version'] = record['version']
portfolio = dict(version='1.2.0', morning_water_only=False,
    products=[dict(id=pid, name=record['name'], frequency='7', match_source='catalog')],
    periods=dict(am=[], pm=[pid]))
for version in (member_afa.CARE_VERSION, member_afa.CARE_ADAPTIVE_VERSION):
    doc = bridge.confirm(bridge.from_portfolio(dict(revision=1, portfolio=portfolio), date_key='2026-12-04'))
    doc = bridge.edit(doc, {'context.concern':'dryness', 'context.discomfort':'none', 'context.goal':'review'})
    member_afa.begin(doc, datetime(2026,12,4,tzinfo=timezone.utc), 'dryness', bridge=bridge, policy_version=version)
    for key, choice in [('skin.dryness_episode','evening_wash'), ('method.evening.wash_method','gentle'),
                        ('routine.evening.postwash_cleanser','r1~evening'),
                        ('r1~evening|method.cleanser_contact_mode','intentional_wait')]:
        turn = member_afa.assess(bridge, doc)
        question, = turn['questions']
        assert question['path'] == key and choice in question['options'], (question, key)
        doc = member_afa.edit(bridge, turn['input'], key, choice)
    turn = member_afa.assess(bridge, doc)
    display = json.loads(turn['afa_display'])
    assert not turn['questions']
    assert [(a['action_id'],a['kb_version']) for a in display['behavior_guidance']['actions']] == [('gently_spread_then_rinse','0.6.2-draft')]
    assert display['kb_sha256'] == RUNTIME['seed_sha256']
    assert member_afa.assess(bridge,json.loads(json.dumps(doc)))['afa_display'] == turn['afa_display']
print(json.dumps(dict(kb_version=engine.kb['metadata']['version'], kb_sha256=engine.sha,
                     member_versions=[member_afa.CARE_VERSION,member_afa.CARE_ADAPTIVE_VERSION],
                     action='gently_spread_then_rinse', isolated_archive=True)))
'''


def check(path):
    with ZipFile(path) as archive, TemporaryDirectory(prefix='poppy-kb062-') as temporary:
        manifest = json.loads(archive.read('public-source-manifest.json'))
        assert len(archive.namelist()) == len(set(archive.namelist()))
        assert all(hashlib.sha256(archive.read(n)).hexdigest() == h for n,h in manifest['files'].items())
        gate = json.loads(archive.read('skin_engine/config/app_public_runtime_review.json'))
        assert gate['public_enabled'] is False and gate['selected'] is False and gate['deployment'] is None
        for name in archive.namelist():
            if name.startswith(('skin_engine/','KB/')) or name == 'public-engine-catalog.json':
                assert '..' not in Path(name).parts and not Path(name).is_absolute()
                archive.extract(name, temporary)
        subprocess.run([sys.executable,'-I','-c',
                        'import sys; sys.path.insert(0,' + repr(temporary) + ');' + SMOKE],
                       cwd=temporary,check=True)


if __name__ == '__main__':
    check(Path(sys.argv[1]))
