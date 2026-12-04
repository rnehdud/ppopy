"""Combine an immutable v3.1 cohort and 250 paired AFA replays with group-disjoint partitions."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from generate_routine_v4 import group
from package_routine_sessions import digest, load, shape


def reserve(groups, count):
    choices = {0: []}
    for key, size in sorted(groups.items(), key=lambda item: digest(item[0])):
        for total, selected in list(choices.items()):
            if total + size <= count:
                choices.setdefault(total + size, selected + [key])
    return set(choices[count])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('old-run', 'historical', 'new', 'retrieved', 'out'):
        parser.add_argument('--'+name, required=True, type=Path)
    args = parser.parse_args()
    pins = json.loads((args.old_run/'splits.json').read_text())
    historical = {s['routine_shape']:s['split'] for s in load(args.historical/'sources.jsonl')}
    sizes = defaultdict(lambda:defaultdict(int))
    lineage = load(args.old_run/'lineage.jsonl')
    pairs = []
    for path in sorted(args.new.glob('*.jsonl')):
        first, second = load(path)
        assert first['family'] == second['family'] and first['source']['portfolio'] == second['source']['portfolio']
        assert first['source']['questions'] != second['source']['questions']
        key = shape(first)
        assert key == shape(second)
        purpose = group(int(first['family'].rsplit('-',1)[1])-1)
        sizes[purpose][key] += 1
        pairs.append(path.name)
        lineage.extend(dict(case_id=r['case_id'], origin='v4', purpose=purpose) for r in (first,second))
    assert len(pairs) == 250
    for purpose, target in [('multiple_cleansers',16),('am_pm_moisturizers',12),
                            ('change_and_response',12),('use_or_nonresponse',10)]:
        groups = sizes[purpose]
        assert not (groups.keys() & (pins.keys() | historical.keys())), purpose
        test = reserve(groups, target)
        pins.update({key:'test' if key in test else 'train' for key in groups})
    for subdir, inputs, old in [('families',args.new,'families'), ('ready',args.retrieved,'retrieved')]:
        dest = args.out/subdir
        dest.mkdir(parents=True,exist_ok=True)
        inherited = (args.old_run/old/'cohort.jsonl').resolve()
        (dest/'cohort.jsonl').write_bytes(inherited.read_bytes())
        with (dest/'extra.jsonl').open('wb') as out:
            for name in pairs:
                out.write((inputs/name).read_bytes())
    (args.out/'splits.json').write_text(json.dumps(pins,indent=2)+'\n')
    (args.out/'lineage.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in lineage))


if __name__ == '__main__':
    main()
