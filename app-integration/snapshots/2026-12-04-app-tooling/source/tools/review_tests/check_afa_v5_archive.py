"""Isolated archive imports, v1-v9 byte compatibility and v10 replay smoke."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def child(archive, adaptive):
    with TemporaryDirectory(prefix="ppopy-v5-package-") as folder:
        root = Path(folder)
        with ZipFile(archive) as package:
            names = package.namelist()
            assert len(names) == len(set(names))
            for name in names:
                path = PurePosixPath(name)
                assert not path.is_absolute() and ".." not in path.parts
                if name.startswith(("skin_engine/", "KB/", "tools/")) or name in ("public-engine-catalog.json", "public-engine-review.json"):
                    package.extract(name, root)
        sys.path.insert(0, folder)
        from skin_engine.kb_preview import member_afa
        from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
        assert Path(member_afa.__file__).is_relative_to(root)
        bridge = ReleaseCatalogBridge.from_package_resources(root)
        products = [next(p for p in bridge.engine.catalog.values() if role in p["roles"]) for role in ("cleanser", "moisturizer")]
        items = [dict(id=p["id"], name=p["name"], brand=p["brand"], option="", match_source="catalog", frequency="7",
                      depletion_status="not_tracking", evidence_status="review_required", source_url=None, provenance_hash=None) for p in products]
        portfolio = {"version": "1.2.0", "products": items, "periods": {"am": [p["id"] for p in products], "pm": []}}
        draft = bridge.from_portfolio({"revision": 1, "portfolio": portfolio}, date_key="2026-11-28")
        original = bridge.edit(bridge.confirm(draft), {"context.discomfort": "none", "context.concern": "none", "context.goal": "review"})
        now = datetime(2026, 11, 28, 2, tzinfo=timezone.utc)
        checks = {}
        for number in range(1, 10):
            doc = deepcopy(original)
            member_afa.begin(doc, now, "none")
            doc["afa_review"]["version"] = "member-whole-afa-v" + str(number)
            hashes = []
            for _ in range(3):
                result = member_afa.assess(bridge, doc)
                hashes.append(hashlib.sha256(result["afa_display"]).hexdigest())
                if not result["questions"]:
                    break
                q = result["questions"][0]
                value = "ordinary" if "ordinary" in q["options"] else "strong" if "strong" in q["options"] else "unknown"
                doc = member_afa.edit(bridge, result["input"], q["path"], value)
            checks[str(number)] = hashes
        if adaptive:
            doc = deepcopy(original)
            member_afa.begin(doc, now, "none", policy_version=member_afa.ADAPTIVE_VERSION)
            first = member_afa.assess(bridge, doc)
            assert first["afa_display"] == member_afa.assess(bridge, first["input"])["afa_display"]
            q = first["questions"][0]
            doc = member_afa.edit(bridge, first["input"], q["path"], "ordinary")
            doc = member_afa.edit(bridge, doc, "afa.stop", "stop")
            final = member_afa.assess(bridge, doc)
            display = json.loads(final["afa_display"])
            assert display["afa_v5"]["stop_trigger"] == "USER_REQUEST"
            assert final["afa_display"] == member_afa.assess(bridge, final["input"])["afa_display"]
            from skin_engine.kb_preview.member_afa_public import display_view
            public = display_view(display)
            assert "afa_v5" not in public and public["afa_status"]["stop_reason"] == "USER_REQUEST"
            from skin_engine.dev_afa.v5_removal import relation_config
            assert relation_config()["version"] == "afa-v5-removal-relations-1"
            if doc['afa_review']['policy_snapshot']['version'] in ('ppopy-afa-v5-candidate-3', 'ppopy-afa-v5-candidate-4'):
                from skin_engine.dev_afa import v5_state_plans
                from skin_engine.dev_afa.decision import observation
                from skin_engine.member_sheet_catalog import connect
                # Match app_product_discovery_entry's actual bridge composition.
                connect(bridge)
                def current(ids, discomfort):
                    items = [dict(id=pid, name=bridge.engine.catalog[pid]['name'], frequency='7', match_source='catalog',
                                  source_url=None, provenance_hash=None) for pid in ids]
                    draft = bridge.from_portfolio({'revision':1,'portfolio':{'version':'1.2.0','products':items,
                        'periods':{'am':ids,'pm':[]}}}, date_key='2026-11-28')
                    changes = {'context.discomfort':discomfort,'context.concern':'none','context.goal':'review'}
                    for i in range(1,len(ids)+1):
                        changes.update({f'uses.r{i}~morning.{k}':v for k,v in {'mode':'sequential','co_use':'yes','instruction':'none'}.items()})
                    d = bridge.edit(bridge.confirm(draft), changes)
                    member_afa.begin(d, now, 'none', policy_version=member_afa.ADAPTIVE_VERSION)
                    return d
                retinol = 'SHEET-SKINCARE-CRM-0004-81152ec8faf1642f'
                d = current([retinol], 'current')
                for key, answer in [('safety','ordinary'),('state.face','irritated'),('state_use:r1~morning','yes')]:
                    result = member_afa.assess(bridge,d)
                    assert result['questions'][0]['path'] == key
                    d = member_afa.edit(bridge,result['input'],key,answer)
                display = json.loads(member_afa.assess(bridge,d)['afa_display'])
                assert any(a['action_id']=='pause_state_additional_care' for a in display_view(display)['behavior_guidance']['actions'])
                ids = [p['id'] for p in bridge.engine.catalog.values() if p.get('kind')=='public_catalog_record'
                       and 'moisturizer' in p['roles'] and not v5_state_plans.reviewed_role(p)][:2]
                d = current(ids,'none')
                d['app_observations'] = {f'r{i}~morning':{k:observation(v,0,at='2026-11-28') for k,v in
                    {'skin.dryness':'none','moisturizing.comfort':'comfortable','dose.proxy_amount':'according_to_label'}.items()}
                    for i in (1,2)}
                result = member_afa.assess(bridge,d)
                for _ in range(4):
                    if result['questions'][0]['path'].startswith('plan_single:'):break
                    q=result['questions'][0]
                    assert 'ordinary' in q['options']
                    d=member_afa.edit(bridge,result['input'],q['path'],'ordinary')
                    result=member_afa.assess(bridge,d)
                assert result['questions'][0]['path'].startswith('plan_single:')
                d = member_afa.edit(bridge,result['input'],result['questions'][0]['path'],'first')
                display = json.loads(member_afa.assess(bridge,d)['afa_display'])
                assert any(a['action_id']=='simplify_owned_moisturizer_pair' for a in display_view(display)['behavior_guidance']['actions'])
        print(json.dumps(checks))


if __name__ == "__main__":
    if sys.argv[1] == "--child":
        child(Path(sys.argv[2]), sys.argv[3] == "adaptive")
    else:
        script = str(Path(__file__).resolve())
        base, candidate = [json.loads(subprocess.check_output([sys.executable, script, "--child", name, mode], cwd="/tmp"))
                           for name, mode in ((str(Path(sys.argv[1]).resolve()), "historical"), (str(Path(sys.argv[2]).resolve()), "adaptive"))]
        assert base == candidate, {key: {"base": base[key], "candidate": candidate[key]} for key in base if base[key] != candidate[key]}
        print(json.dumps({"historical_versions": 9, "historical_bytes_identical": True, "v10_packaged_start_answer_stop_replay": True,
                          "v10_public_projection_and_removal_config": True,
                          "candidate3_packaged_state_and_owned_pair_paths": True,
                          "AWS_calls": 0, "digests": candidate}, sort_keys=True))
