"""Replay 250 fresh catalog routines, with two real AFA response paths per family."""
import argparse
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from random import Random

import generate_routine_sessions as legacy
import generate_routine_v3 as previous


def group(n):
    return ('multiple_cleansers' if n < 180 else 'am_pm_moisturizers' if n < 240 else
            'change_and_response' if n < 300 else 'use_or_nonresponse')


def layout(topic, n):
    p, period = previous.layout(topic, n)
    cat = legacy.BRIDGE.engine.catalog
    rng = Random(f'v4/{topic}/{n}')
    periods = p['periods']
    category = 'cleanser' if group(n) == 'multiple_cleansers' else 'moisturizer'
    # Avoid carrying old schedules onto different periods while preserving product counts.
    p['weekly_plans'] = {}
    def available(role):
        used = {x['id'] for x in p['products']}
        pool = [i for i in legacy.POOLS[role] if i not in used
                and not previous.EXTRA_USE.search(cat[i]['name'])
                and not legacy.SPECIAL_USE.search(cat[i]['name'])]
        return pool
    if category == 'cleanser':
        water = next(x['id'] for x in p['products'] if '클렌징워터' in x['name'].replace(' ',''))
        foam = next((i for i in periods['pm'] if cat[i]['category']=='cleanser' and i != water and '폼' in cat[i]['name']), None)
        if foam is None:
            pool = available(category)
            foam_ids = [pid for pid in pool if '폼' in cat[pid]['name']]
            if not foam_ids:
                raise ValueError('No verified foam cleanser for the paired routine')
            # Preserve the seeded draw sequence of the published local cohort.
            for _ in range(len(pool)):
                candidate = rng.choice(pool)
                if candidate in foam_ids:
                    foam = candidate
                    break
            else:
                foam = rng.choice(foam_ids)
        slots = {'am': [foam], 'pm':[water,foam]}
    else:
        pm = next(i for i in periods['pm'] if cat[i]['category']==category)
        am = rng.choice(available(category))
        slots = {'am':[am], 'pm':[pm]}
    for slot, additions in slots.items():
        ids = [i for i in periods[slot] if cat[i]['category'] != category]
        if category == 'cleanser':
            periods[slot] = additions + ids
        else:
            index = next((j for j,i in enumerate(ids) if cat[i]['category']=='sunscreen'),len(ids))
            periods[slot] = ids[:index] + additions + ids[index:]
        for pid in additions:
            if not any(x['id']==pid for x in p['products']):
                p['products'].append(dict(id=pid,name=cat[pid]['name'],frequency='7',match_source='catalog'))
    for x in p['products']:
        active = any(x['id'] in ids for ids in periods.values())
        x['frequency'] = str(max(1,int(x['frequency']))) if active else '0'
    if any(cat[i]['category']=='cleanser' for i in periods['am']):
        p['morning_water_only'] = False
    return p, period


def scenario(topic,n,v,period):
    concern, script = previous.scenario(topic,n,v,period)
    if topic == 'dry_wash':
        script['skin.dryness_episode'] = 'morning_wash' if v==0 else 'evening_wash'
        script['wash_method'] = 'delay' if n%2 else 'towel'
    return concern,script


def replay(job):
    topic,n,out = job
    variants = {'multiple_cleansers':(0,2), 'am_pm_moisturizers':(0,1),
                'use_or_nonresponse':(3,4), 'change_and_response':(2,0) if n%4<2 else (1,3)}
    return legacy.family(job, make_layout=layout, make_scenario=scenario, variants=variants[group(n)])


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--catalog-root',type=Path,required=True)
    ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--pilot',action='store_true')
    args=ap.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    jobs=[]
    for n in range(100,350):
        if args.pilot and n%10:continue
        topic={'multiple_cleansers':'sun_removal','am_pm_moisturizers':'dry_wash',
               'change_and_response':'retinoid' if n%2 else 'exfoliant','use_or_nonresponse':'sun_removal'}[group(n)]
        jobs.append((topic,n,args.out))
    with ProcessPoolExecutor(max_workers=3,initializer=legacy.initialize,initargs=(args.catalog_root,),
                             mp_context=multiprocessing.get_context('spawn')) as pool:
        for key in pool.map(replay,jobs):print(key,flush=True)
