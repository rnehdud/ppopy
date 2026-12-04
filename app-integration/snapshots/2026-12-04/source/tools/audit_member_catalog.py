"""Offline member registry coverage, identity and paired search-cost evidence."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from zipfile import ZipFile

from skin_engine.member_catalog import from_source
from skin_engine.member_sheet_catalog import RESOURCE, HISTORY, merge_search, compact
from skin_engine.consumer_api import search_catalog_products


def audit(package):
    with ZipFile(package) as archive:
        raw = archive.read('public-engine-catalog.json')
    source = json.loads(raw)
    registry = from_source(source)
    active = json.loads(RESOURCE.read_bytes()); history = json.loads(HISTORY.read_bytes())
    assert registry.active_ids == {p['product']['product_id'] for p in source['products']} | active.keys()
    assert set(registry.products) == registry.active_ids | history.keys()
    queries = ['라운드랩', '독도 로션', '웰라쥬', '에어핏', '세타필', next(iter(active))]
    samples=[]
    for query in queries:
        old_times=[]; new_times=[]
        for _ in range(5):
            start=perf_counter();old=merge_search(query, search_catalog_products(query,source));old_times.append(perf_counter()-start)
            start=perf_counter();new=registry.search(query,include_ingredients=False);new_times.append(perf_counter()-start)
            assert new == old
        samples.append(dict(query=query,old_median_ms=round(median(old_times)*1000,3),
            unified_median_ms=round(median(new_times)*1000,3),same_candidates=True))
    names=Counter((compact(p['brand']),compact(p['name'])) for pid,p in registry.products.items() if pid in registry.active_ids)
    return dict(scope='offline public catalog only; no account or cloud I/O; warm paired samples',
        inventory=registry.inventory(), legacy_bytes_sha256=sha256(raw).hexdigest(),
        active_sheet_sha256=sha256(RESOURCE.read_bytes()).hexdigest(),
        historical_sheet_sha256=sha256(HISTORY.read_bytes()).hexdigest(),
        same_name_groups=sum(n>1 for n in names.values()),
        identity_policy='same name is not proof of same SKU/formula; no IDs merged or rewritten',
        formula_status=dict(Counter(p['status'] for p in active.values())),search=samples)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();report=audit(args.package)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
