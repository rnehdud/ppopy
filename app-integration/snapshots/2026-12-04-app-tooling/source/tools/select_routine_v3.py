"""Select frozen v2 families and pin structural groups to their original splits."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import json
from package_routine_sessions import digest, load, shape


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('old','new','out'):parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    old=args.old
    sources=load(old/'sources.jsonl')
    catalog={p['product_id']:p for p in load(old/'catalog.jsonl')}
    actions={r['case_id']:r['actions'] for r in load(old/'baseline.jsonl')}
    wires={r['case_id']:r['request'] for s in ('train','dev','test') for r in load(old/(s+'.jsonl'))}
    keep={};exceptions=defaultdict(list)
    for s in sources:
        if s['variant']!=0:continue
        p=s['portfolio'];ids=set(p['periods']['am']+p['periods']['pm'])
        categories={catalog[i]['category'] for i in ids}
        if {'cleanser','moisturizer'}<=categories:
            keep[s['family']]='registered_cleanser_and_moisturizer'
        elif p['morning_water_only'] and 'cleanser' not in categories:
            exceptions['reported_morning_water_only_no_registered_cleanser'].append(s)
        elif any(i['id'] not in ids for i in p['products']):
            exceptions['owned_product_outside_registered_routine'].append(s)
        elif len(ids)==1:
            exceptions['only_one_product_registered'].append(s)
        else:
            exceptions['incomplete_registered_routine'].append(s)
    assert len(keep)==80
    # Round-robin across purpose and topic, favour distinct layouts within each purpose.
    lists={}
    for label,group in exceptions.items():
        by_topic=defaultdict(list)
        for s in sorted(group,key=lambda s:digest(s['family'])):by_topic[s['topic']].append(s)
        lists[label]=[s for i in range(len(group)) for topic,items in sorted(by_topic.items()) if i<len(items) for s in [items[i]]]
    while len(keep)<100:
        for label,ls in sorted(lists.items()):
            if ls and len(keep)<100:keep[ls.pop(0)['family']]=label
    rows=[]; lineage=[]
    for s in sources:
        if s['family'] not in keep:continue
        key=s['case_id'];wire=dict(wires[key]);wire['rag_chunks']=[]
        wire['allowed_evidence_refs']=[ref for ref in wire['allowed_evidence_refs'] if not ref.startswith('ref:')]
        rows.append(dict(case_id=key,topic=s['topic'],family=s['family'],variant=s['variant'],request=wire,baseline=actions[key],
                         source={k:s[k] for k in ('questions','context','concern','portfolio','policy','day')}))
        lineage.append(dict(case_id=key,origin='v2',purpose=keep[s['family']]))
    for path in sorted(args.new.glob('*.jsonl')):
        fresh=load(path);assert len(fresh)==5
        rows.extend(fresh)
        lineage.extend(dict(case_id=r['case_id'],origin='new',purpose='registered_basic_routine') for r in fresh)
    pins={s['routine_shape']:s['split'] for s in sources}
    groups=defaultdict(set)
    for r in rows:groups[shape(r)].add(r['family'])
    assignment={g:pins[g] for g in groups if g in pins}
    # Reserve fresh contrasts in both evaluation partitions for the two revised topics.
    for topic in ('sun_exposure','sun_removal'):
        available=sorted((g for g in groups if g not in assignment and
                          all(f.startswith(topic+'-') for f in groups[g])),
                         key=lambda g:(len(groups[g]),digest(g)))
        for split,group in zip(('test','dev'),available[:2],strict=True):
            assignment[group]=split
    used=Counter()
    for g,split in assignment.items():used[split]+=len(groups[g])
    dev=20-used['dev'];test=30-used['test']
    states={(0,0):{}}
    for group in sorted(set(groups)-assignment.keys(),key=digest):
        n=len(groups[group]);next_states={}
        for (d,t),m in states.items():
            for split,dd,tt in [('train',d,t),('dev',d+n,t),('test',d,t+n)]:
                if dd<=dev and tt<=test:next_states.setdefault((dd,tt),{**m,group:split})
        states=next_states
    assignment.update(states[dev,test])
    assert len(rows)==len({r['case_id'] for r in rows})==1000
    assert all(sum(len(groups[g]) for g,s in assignment.items() if s==split)==n for split,n in [('dev',20),('test',30),('train',150)])
    args.out.mkdir(exist_ok=True,parents=True);families=args.out/'families';families.mkdir(exist_ok=True)
    (families/'cohort.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows))
    (args.out/'splits.json').write_text(json.dumps(assignment,indent=2)+'\n')
    (args.out/'lineage.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in lineage))
    print('cases by origin and purpose',Counter(r['purpose'] for r in lineage),'pinned families',used)
if __name__=='__main__':main()
