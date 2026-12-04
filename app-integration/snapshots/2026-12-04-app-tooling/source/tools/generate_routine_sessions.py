"""Replay synthetic members through the local verified member runtime; no network."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from inspect import signature
import json
import multiprocessing
from pathlib import Path
from random import Random
import re

from skin_engine.kb_preview import member_afa, recommendation_plan
from skin_engine.kb_preview.release_catalog import PopulationScopedReleaseBridge
from skin_engine.member_sheet_catalog import connect

DAY = '2026-12-02'
NOW = datetime.fromisoformat(DAY).replace(tzinfo=timezone.utc)
TOPICS = ('dry_wash', 'retinoid', 'exfoliant', 'layering', 'toner', 'cleanser',
          'moisturizer', 'sun_exposure', 'sun_removal', 'recent_change')
EXCLUDE = re.compile(r'바디|바디워시|두피|샴푸|풋크림|핸드크림|남성청결|여성청결|애프터쉐이브|클렌징티슈|아이리무버|립앤아이|헤어|반려|강아지|강력접착|잡티패치|제모')
SPECIAL_USE = re.compile(r'아이\s*크림|아이\s*세럼|아이\s*패치|아이컨투어|눈가\s*전용|다크서클|넥\s*크림|풋\s*크림|마스크팩|립\s*밤|트래블\s*키트|스타터\s*키트|키즈|베이비|아기용|주니어|\+[^)]{0,22}(?:미스트앰플|크림|마스크팩|선크림|세럼|패드|클렌저)')
BRIDGE = None
POOLS = None


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def initialize(catalog_root):
    global BRIDGE, POOLS
    BRIDGE = connect(PopulationScopedReleaseBridge.from_package_resources(catalog_root))
    POOLS = defaultdict(list)
    for pid in sorted(BRIDGE.member_catalog.active_ids):
        p = BRIDGE.engine.catalog.get(pid, {})
        profile = p.get('care_profile', {})
        if not profile.get('verified_formula_for_decision') or EXCLUDE.search(p.get('name', '')):
            continue
        roles = set(profile['care_roles'])
        category = p['category']
        if category in ('cleanser', 'sunscreen', 'moisturizer', 'toner', 'serum') and not roles:
            if category == 'toner' and re.search('패드|필링|각질|스프레이|토닝패드', p['name']):
                continue
            if category == 'cleanser' and not re.search('폼|젤|젤클렌|클렌징 밀크|클렌징밀크', p['name']):
                continue
            if category == 'moisturizer' and not re.search('크림|로션|에멀전', p['name']):
                continue
            POOLS[category].append(pid)
        if category in ('serum', 'toner'):
            for role in ('retinoid', 'aha_exfoliating', 'bha_exfoliating', 'pha_exfoliating', 'lha_exfoliating'):
                if role in roles:
                    POOLS[role].append(pid)


def layout(topic, n):
    rng = Random(f'ppopy-routine-v1/{topic}/{n}')
    selected = {}
    def pick(role):
        if role not in selected:
            selected[role] = rng.choice(POOLS[role])
            def eligible(pid):
                name = BRIDGE.engine.catalog[pid]['name']
                return not SPECIAL_USE.search(name) and not (role=='toner' and '미스트' in name)
            if not eligible(selected[role]):
                replacements = [pid for pid in POOLS[role] if eligible(pid)]
                selected[role] = Random(f'face/{topic}/{n}/{role}').choice(replacements)
        return selected[role]
    acid = ('aha_exfoliating', 'bha_exfoliating', 'pha_exfoliating', 'lha_exfoliating')[n % 4]
    main = {'dry_wash':'cleanser', 'retinoid':'retinoid', 'exfoliant':acid, 'layering':'retinoid',
            'toner':'toner', 'cleanser':'cleanser', 'moisturizer':'moisturizer',
            'sun_exposure':'sunscreen','sun_removal':'sunscreen','recent_change':'serum'}[topic]
    target = pick(main)
    # All five sibling sessions use the same inventory, schedule and product versions.
    period = 'am' if n % 2 == 0 else 'pm'
    if topic in ('retinoid','exfoliant','layering','recent_change'):
        period = 'pm'
    if topic in ('sun_exposure','sun_removal'):
        period = 'am'
    periods = {'am':[], 'pm':[]}
    other = 'pm' if period == 'am' else 'am'
    periods[period] = [target]
    if topic == 'layering':
        periods[period].append(pick(('aha_exfoliating','bha_exfoliating')[n % 2]))
    if topic in ('sun_removal','dry_wash'):
        if topic == 'sun_removal':
            periods['pm'] = [pick('cleanser')]
        else:
            periods[period].append(pick('moisturizer'))
    if topic in ('retinoid','exfoliant','layering','toner','recent_change'):
        if n % 3: periods[period].insert(0, pick('cleanser'))
        if n % 4 in (2, 3): periods[period].append(pick('moisturizer'))
    if topic == 'dry_wash':
        periods[other] = [pick('moisturizer')]
    elif topic != 'sun_removal':
        if n % 4 in (1,3): periods[other].append(pick('toner' if main != 'toner' else 'serum'))
        if topic in ('retinoid','exfoliant','layering','recent_change') and n % 4 in (0,3):
            periods['am'].append(pick('sunscreen'))
    if n % 5 in (2, 4) and topic in ('dry_wash', 'retinoid', 'exfoliant', 'layering', 'toner', 'recent_change'):
        for slot, first, last in [('am', 'moisturizer', 'sunscreen'), ('pm', 'cleanser', 'moisturizer')]:
            ids = periods[slot]
            if pick(first) not in ids:
                ids.insert(0 if slot == 'pm' else len(ids), pick(first))
            if pick(last) not in ids:
                ids.append(pick(last))
    if topic == 'sun_removal':
        if n % 2:
            periods['am'].insert(0, pick('moisturizer'))
        if n % 3 == 1:
            periods['pm'].append(pick('toner'))
        if n % 4 in (1, 3):
            periods['pm'].append(pick('moisturizer'))
    owned = [target] + list(dict.fromkeys(periods['am'] + periods['pm']))
    if n % 5 != 0:
        inactive = next((x for x in rng.sample(POOLS['serum'],len(POOLS['serum'])) if x not in owned and not SPECIAL_USE.search(BRIDGE.engine.catalog[x]['name'])), None)
        if inactive: owned.append(inactive)
    owned = list(dict.fromkeys(owned))
    products = []
    for i, pid in enumerate(owned):
        active = pid in periods['am'] + periods['pm']
        frequency = str((n + i * 3) % 7 + 1) if active else '0'
        products.append(dict(id=pid,name=BRIDGE.engine.catalog[pid]['name'],frequency=frequency,match_source='catalog'))
    weekly = {}
    if n % 3 == 1:
        for product in products:
            pid = product['id']
            count = int(product['frequency'])
            today = NOW.isoweekday()
            days = sorted([today] + rng.sample([d for d in range(1, 8) if d != today], count - 1)) if count else []
            if days:
                weekly[pid] = dict(mode='weekdays', **{slot:days if pid in ids else [] for slot, ids in periods.items()})
    portfolio = dict(version='1.3.0',products=products,periods=periods,weekly_plans=weekly,
                     morning_water_only=n % 3 != 0 and not any(BRIDGE.engine.catalog[i]['category']=='cleanser' for i in periods['am']))
    return portfolio, ('morning' if period=='am' else 'evening')


# Answers describe reported experiences. They never inspect engine outcomes.
def scenario(topic, n, variant, period):
    v = variant
    use = 'r1~' + period
    case = {}
    if topic in ('dry_wash','retinoid','exfoliant','layering','toner'):
        phase = period + ('_wash' if topic=='dry_wash' else '_care')
        if topic in ('retinoid','exfoliant') and v in (2,3) and n % 2:
            phase = 'later'
        case['skin.dryness_episode'] = phase
        if topic == 'dry_wash':
            case['wash_method'] = ('towel','rub','hot','delay',('skipped' if n%2 else 'gentle'))[v]
        else:
            case['dryness_product'] = 'sequence' if topic=='layering' and v in (0,1,2) else use
            case['dryness_preceding_product'] = use
            case['layered_pair'] = ('yes','no','unknown','no','no')[v]
            response = ('comfortable','started','increased','repeated_tight',('worsening' if n%2 else 'individual'))[v]
            if topic == 'layering': response=('comfortable','comfortable','tight','comfortable','uncomfortable')[v]
            if topic == 'toner': response=('tight','tight','comfortable','irritated','uncomfortable')[v]
            case.update(dryness_application_response=response,layered_with='none',
                        toner_application=('repeated','gentle','gentle','gentle','gentle')[v])
        return 'dryness', case
    case.update({
        'method.friction':('strong','gentle','gentle','strong','unknown')[v] if topic=='cleanser' else 'gentle',
        'method.drying':('pat_gently','rubbing_strongly','pat_gently','rubbing_strongly','skipped')[v] if topic=='cleanser' else 'pat_gently',
        'method.water_temperature':'lukewarm',
        'moisturizing.after_wash_delay':('until_completely_dry','prompt_while_slightly_damp','prompt_while_slightly_damp','unknown','until_completely_dry')[v],
        'moisturizing.comfort':('comfortable','comfortable','persistent_stinging','unknown','comfortable')[v],
        'skin.dryness':('persistent','none','persistent','unknown','none')[v],
        'sun.outdoor_time':('prolonged','prolonged','none','none','unknown')[v],
        'sun.coverage_gaps':('none','intentional_exposed_gaps','none','intentional_exposed_gaps','skipped')[v],
        'sun.reapplication':('none','matched_to_exposure_and_label','matched_to_exposure_and_label','none','unknown')[v],
        'sun.sweat':('yes','no','no','yes','unknown')[v],
        'context.product_discomfort': 'exception' if topic=='recent_change' and v==4 else 'ordinary',
        'actual_use':'yes', 'context.product_instructions':'ordinary','removal_label':('unknown','unknown','unknown','unknown','skipped')[v],
        'removal_method':'unknown', 'milk_directions':'unknown',
        'breakout_focus':('new','mismatch','contact','unknown','done')[v],
        'breakout_product':'r1','breakout_contact':'unknown','product_comfort':'yes',
        'state.face':'none','avoid_fragrance':'no'})
    if topic=='sun_removal':
        # Reported label and actual method are independent; avoid assigning fictitious
        # manufacturer instructions to the real SKU. Only report uninspected labels.
        case['removal_method']=('water','milk','foam','unused','unknown')[v]
    concern = {'recent_change':'recent_breakout','cleanser':'friction','sun_removal':'friction'}.get(topic, 'none')
    if topic == 'moisturizer' and v == 2:
        case['actual_use'] = 'no'
        case['context.product_discomfort'] = 'exception'
    return concern, case


def choose(path, options, script):
    local = path.split('|')[-1]
    for key in (path, local, local.rsplit('.',1)[-1], local.split(':')[0], local.split(':')[-1]):
        if key in script and script[key] in options:
            return script[key]
    raise ValueError(f'Unauthored answer {path}: {options}')


def family(job, *, make_layout=layout, make_scenario=scenario, adaptive_topics=('cleanser','sun_exposure'), variants=range(5)):
    from skin_engine.kb_preview import field_context, member_slm_request
    topic, n, output = job
    portfolio, period = make_layout(topic,n)
    fid = f'{topic}-{n+1:02}'
    result = []
    for v in variants:
        concern, script = make_scenario(topic,n,v,period)
        discomfort = 'current' if (topic=='recent_change' and v in (0,4) or topic=='moisturizer' and v==2) else 'none'
        context = dict(population='adult',goal='review',concern='other' if concern=='recent_breakout' else concern,discomfort=discomfort)
        envelope=dict(revision=1,portfolio=portfolio)
        doc=BRIDGE.confirm_member_context(BRIDGE.from_portfolio(envelope,date_key=DAY),context)
        version = member_afa.CARE_ADAPTIVE_VERSION if topic in adaptive_topics else member_afa.CARE_VERSION
        # Historical cohorts retain their original questionnaire, also on a newer runtime.
        pin = {'focused_questions':False} if 'focused_questions' in signature(member_afa.begin).parameters else {}
        member_afa.begin(doc,NOW,concern,bridge=BRIDGE,policy_version=version,**pin)
        recommendation_plan.enable_new_review(doc['afa_review'])
        field_context.enable(doc,envelope)
        transcript=[]
        while True:
            turn=member_afa.assess(BRIDGE,doc)
            if not turn['questions']: break
            q,=turn['questions']
            try: answer=choose(q['path'],q['options'],script)
            except ValueError as exc: raise ValueError(f'{fid}/{v}: {exc}') from exc
            if len(transcript)>=24 or any(t['id']==q['path'] for t in transcript):
                raise ValueError('Unbounded question sequence')
            transcript.append(dict(id=q['path'],question=q['text'],choices=q['labels'],answer=answer))
            doc=member_afa.edit(BRIDGE,turn['input'],q['path'],answer)
        raw=json.loads(turn['afa_display'])
        request=member_slm_request.from_saved_result(raw,turn['answer_controls'])
        rows=request['context']['routine_configuration']
        assert [r['product_id'] for r in rows]==[p['id'] for p in portfolio['products']]
        assert [r['frequency'] for r in rows]==[p['frequency'] for p in portfolio['products']]
        for key, label in [('am','morning'),('pm','evening')]:
            assert [pid for _,pid in sorted((r['period_orders'][label],r['product_id']) for r in rows if label in r['period_orders'])] == portfolio['periods'][key]
        assert all(r['product_version']==BRIDGE.engine.catalog[r['product_id']]['version'] for r in rows)
        result.append(dict(case_id=f'{fid}-{v+1}',family=fid,topic=topic,variant=v,
                           source=dict(portfolio=portfolio,context=context,concern=concern,day=DAY,policy=version,
                                       questions=transcript),request=request,
                           baseline=[{'id':a['action_id'],'uses':a['use_ids']} for a in raw['behavior_guidance']['actions']]))
    path=output/(fid+'.jsonl')
    tmp=path.with_suffix('.tmp')
    tmp.write_text(''.join(encode(r)+'\n' for r in result))
    tmp.replace(path)
    return fid


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog-root',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--examples',type=int,default=20,choices=range(1,21))
    args=parser.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    jobs=[(topic,n,args.out) for n in range(args.examples) for topic in TOPICS]
    with ProcessPoolExecutor(max_workers=args.workers,mp_context=multiprocessing.get_context('spawn'),initializer=initialize,initargs=(args.catalog_root,)) as executor:
        futures = [executor.submit(family, job) for job in jobs]
        failures = []
        for i, future in enumerate(as_completed(futures), 1):
            try:
                group = future.result()
                if i % 10 == 0: print(f'{i} families processed, latest {group}', flush=True)
            except (ValueError, KeyError, AssertionError) as exc:
                failures.append(str(exc))
                print(str(exc), flush=True)
        if failures:
            raise SystemExit(f'{len(failures)} families require review')

if __name__=='__main__':
    main()
