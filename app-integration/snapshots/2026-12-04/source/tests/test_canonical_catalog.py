"""Migration invariants across raw evidence, search, registration and saved routines."""
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile
import pytest
from skin_engine.canonical_catalog import load, decode, RESOURCE
from skin_engine.member_catalog import from_source
from tools.build_canonical_catalog import build, OFFER


def source():
    with ZipFile('build/member-afa-rc/sealed-auth26.zip') as package:
        return json.loads(package.read('public-engine-catalog.json'))


def test_reproducible_catalog_preserves_all_original_records_and_versions():
    actual=load()
    assert actual==build()
    registry=from_source(source())
    active=json.loads(Path('skin_engine/config/member_sheet_catalog.json').read_bytes())
    history=json.loads(Path('skin_engine/config/member_sheet_catalog_history.json').read_bytes())
    for pid,old in (active|history).items():
        row=actual['records'][pid]
        assert row['history']['sheet_observation']==old
        assert row['product']['version']==old['version']
        assert row['original_names']==[old['name']]
        if pid in history:assert not row['active']
    for entry in source()['products']:
        pid=entry['product']['product_id']
        assert actual['records'][pid]['history']['original_entry']==entry
    for pid in registry.active_ids:
        row=registry.records[pid]
        assert row['name'] and not OFFER.search(row['name'])
        assert registry.search(pid)['candidates'][0]['name']==registry.products[pid]['name']


def test_unknown_sets_remain_resolvable_but_are_never_single_registration_candidates():
    registry=from_source(source())
    for pid,row in registry.records.items():
        if row['name'] is not None:continue
        assert row['original_names']
        assert not row['active']
        assert not registry.search(pid)['candidates']
        assert registry.products[pid]['version']
        assert '기획' not in registry.products[pid]['name']
    # SPF and B5+ are real single-product names, not bundle quantities.
    for pid in ['SHEET-SKINCARE-CRM-0662-864061515962984e','SHEET-SUNSCREEN-SUN-0209-6ec653c45b13cd09']:
        assert pid in registry.active_ids


def test_search_does_not_read_import_catalogs_or_transform_names(monkeypatch):
    registry=from_source(source())
    def no_read(*args,**kwargs):raise AssertionError('Runtime import file read')
    monkeypatch.setattr('skin_engine.member_sheet_catalog.catalog',no_read)
    monkeypatch.setattr('skin_engine.catalog_display_names.project_display_names',no_read)
    result=registry.search('토리든 다이브인 저분자 히알루론산 세럼 50ml')
    assert result['candidates']
    assert all(row['name']==registry.records[row['product_id']]['name'] for row in result['candidates'])


def test_invalid_or_duplicate_canonical_identity_fails_closed():
    with pytest.raises(ValueError,match='Duplicate'):
        decode(b'{"schema":1,"schema":2}')
    doc=deepcopy(load());pid=next(iter(doc['records']));doc['records'][pid]['product']['id']='other'
    with pytest.raises(ValueError,match='identity'):decode(json.dumps(doc).encode())
    bad=deepcopy(source());bad['products'][0]['product']['name']='tampered'
    with pytest.raises(ValueError,match='rebuild'):from_source(bad)


def test_source_name_joins_do_not_silently_accept_raw_token_differences():
    rejected={r['product_id'] for r in load()['name_link_rejections']}
    assert {'한율-204014','브링그린-248626','AHC-223207'}<=rejected


def test_warm_catalog_does_not_reread_file_and_replacement_invalidates(tmp_path, monkeypatch):
    from skin_engine import canonical_catalog
    path=tmp_path/'catalog.json';path.write_bytes(b'first')
    monkeypatch.setattr(canonical_catalog,'RESOURCE',path)
    assert canonical_catalog.raw_catalog()==b'first'
    original_read=Path.read_bytes
    def no_read(self):raise AssertionError('Repeated catalog read')
    monkeypatch.setattr(Path,'read_bytes',no_read)
    assert canonical_catalog.raw_catalog()==b'first'
    monkeypatch.setattr(Path,'read_bytes',original_read)
    replacement=tmp_path/'new.json';replacement.write_bytes(b'other');replacement.replace(path)
    assert canonical_catalog.raw_catalog()==b'other'
    path.unlink()
    with pytest.raises(FileNotFoundError):canonical_catalog.raw_catalog()
