"""Regression: a prepared rotation must fetch the receipted base and probe the new version."""
import ast,json,hashlib
from pathlib import Path
from zipfile import ZipFile
from tools.prepare_afa_latency_release import prepare


def test_receipted_rotation_targets_and_preserves_release_boundaries(tmp_path):
    base=Path('build/afa-latency-20261129/auth37b')
    out=tmp_path/'auth38';proof=prepare(base,out)
    assert proof['SDK_calls']==0 and proof['base_version']==37 and proof['next_version']==38
    run=ast.parse((out/'fixed/run.py').read_text())
    fetch=[node for node in ast.walk(run) if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='get_function']
    assert len(fetch)==1
    assert next(k.value.value for k in fetch[0].keywords if k.arg=='Qualifier')=='37'
    operation=ast.parse((out/'fixed/operation.py').read_text())
    invoke=[node for node in ast.walk(operation) if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
            and node.func.attr=='call' and len(node.args)>1 and isinstance(node.args[1],ast.Constant) and node.args[1].value=='invoke']
    assert len(invoke)==1
    assert next(k.value.value for k in invoke[0].keywords if k.arg=='Qualifier')=='38'
    with ZipFile(base/'sealed-auth37.zip') as old,ZipFile(out/'sealed-auth38.zip') as new:
        for name in ['skin_engine/config/app_owner_review_allowance.json','skin_engine/config/afa_v5_rollout.json',
                     'skin_engine/config/afa_v5.json','skin_engine/config/app_data_use_release_policy.json']:
            assert old.read(name)==new.read(name)
        for name in ['v5_adapter.py','v5_policy.py','v5_plan.py','v5_removal.py','v5_state_plans.py']:
            path='skin_engine/dev_afa/'+name
            assert old.read(path)==new.read(path)
        gate=json.loads(new.read('skin_engine/config/app_public_runtime_review.json'))
        assert gate['research_enabled'] is False and gate['deployment']['function_arn'].endswith(':38')


def test_version_inventory_accounts_for_latest_and_follows_service_pages():
    from tools.prepare_afa_latency_release import listed_versions
    first = ['$LATEST', *map(str, range(1, 50))]
    expected = {*first, '50'}
    calls = []
    def fetch(service, action, **args):
        calls.append(args)
        assert service == 'lambda' and action == 'list_versions_by_function'
        if 'Marker' in args:
            return {'Versions': [{'Version': '50'}]}
        return {'Versions': [{'Version': v} for v in first], 'NextMarker': 'page-two'}
    assert listed_versions(fetch, 'poppy', expected)
    assert len(calls) == 2 and calls[1]['Marker'] == 'page-two'
    def duplicate(*args, **kwargs):
        return {'Versions':[{'Version':'50'}], 'NextMarker':'loop'}
    assert not listed_versions(duplicate, 'poppy', expected)
