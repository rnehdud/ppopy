"""Replay ten fresh member portfolios in each topic with registered basic care."""
import argparse
import multiprocessing
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from random import Random

import generate_routine_sessions as legacy


EXTRA_USE = re.compile(r'레티[놀날]|필링|스크럽|브라이트닝|화이트닝|각질|잡티|주름|탄닝|마사지|제모')


def layout(topic,n):
    portfolio, period = legacy.layout(topic,n)
    catalog=legacy.BRIDGE.engine.catalog
    rng=Random(f'routine-v3/{topic}/{n}')
    periods=portfolio['periods']
    water_ids=sorted(i for i in legacy.BRIDGE.member_catalog.active_ids if
        '클렌징워터' in catalog.get(i,{}).get('name','').replace(' ','') and
        catalog[i]['care_profile'].get('verified_formula_for_decision') and catalog[i]['category']=='cleanser')
    def pool_pick(role):
        ids=[i for i in legacy.POOLS[role] if not legacy.SPECIAL_USE.search(catalog[i]['name'])
             and not EXTRA_USE.search(catalog[i]['name'])]
        return rng.choice(ids)
    def register(pid):
        if not any(p['id']==pid for p in portfolio['products']):
            portfolio['products'].append(dict(id=pid,name=catalog[pid]['name'],frequency='7',match_source='catalog'))
    if topic=='sun_removal':
        # The registered cleanser varies across families; each sibling reports its own actual method.
        water=water_ids[(n-20)%len(water_ids)]
        if n%2==0:
            periods['pm']=[i for i in periods['pm'] if catalog[i]['category']!='cleanser']
            periods['pm'].insert(0,water)
        register(water)
    if not any(catalog[i]['category']=='cleanser' for i in periods['pm']):
        pid=next((i for i in periods['am'] if catalog[i]['category']=='cleanser'),None) or pool_pick('cleanser')
        register(pid);periods['pm'].insert(0,pid)
    if not any(catalog[i]['category']=='moisturizer' for i in periods['pm']):
        pid=next((i for i in periods['am'] if catalog[i]['category']=='moisturizer'),None) or pool_pick('moisturizer')
        register(pid);periods['pm'].append(pid)
    # Keep each slot and frequency, including the target row if moisturizer is the focus.
    for p in portfolio['products']:
        old=p['id']
        if catalog[old]['category']!='moisturizer' or not EXTRA_USE.search(p['name']):
            continue
        used={item['id'] for item in portfolio['products']}
        replacements=[i for i in legacy.POOLS['moisturizer'] if i not in used and
                      not legacy.SPECIAL_USE.search(catalog[i]['name']) and not EXTRA_USE.search(catalog[i]['name'])
                      and re.search('수분|보습|장벽|세라마이드',catalog[i]['name'])]
        new=rng.choice(replacements)
        p.update(id=new,name=catalog[new]['name'])
        for slot,ids in periods.items():
            periods[slot]=[new if i==old else i for i in ids]
        if old in portfolio['weekly_plans']:
            portfolio['weekly_plans'][new]=portfolio['weekly_plans'].pop(old)
    for p in portfolio['products']:
        slots=[slot for slot,ids in periods.items() if p['id'] in ids]
        if not slots:
            p['frequency']='0'
            portfolio['weekly_plans'].pop(p['id'],None)
        plan=portfolio['weekly_plans'].get(p['id'])
        if plan:
            days=plan['am'] or plan['pm']
            for slot in periods:plan[slot]=days if slot in slots else []
    return portfolio,period


def scenario(topic,n,v,period):
    concern,script=legacy.scenario(topic,n,v,period)
    if topic=='sun_removal':
        script['removal_method']=('water','water_rinse','foam','unused','unknown')[v]
    if topic!='moisturizer':
        script.update({'moisturizing.after_wash_delay':'unknown',
                       'moisturizing.comfort':'unknown','skin.dryness':'none'})
    return concern,script


def generate(job):
    return legacy.family(job,make_layout=layout,make_scenario=scenario,
                         adaptive_topics=('cleanser','sun_exposure','moisturizer'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('catalog-root','out'):parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    jobs=[(topic,n,args.out) for n in range(20,30) for topic in legacy.TOPICS]
    with ProcessPoolExecutor(max_workers=3,initializer=legacy.initialize,initargs=(args.catalog_root,),
                             mp_context=multiprocessing.get_context('spawn')) as pool:
        for result in pool.map(generate,jobs):print(result,flush=True)
