"""Offline joint face-routine acquisition task. No member data or app route."""
from functools import lru_cache
from hashlib import sha256
from itertools import product
from random import Random
import json
from pathlib import Path

from skin_engine.kb_preview.engine import PreviewEngine


_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parents[3]
_MANIFEST = json.loads((_HERE / 'source-manifest.json').read_text())
for _name, _expected in _MANIFEST['shared_dependencies'].items():
    if sha256((_ROOT / _name).read_bytes()).hexdigest() != _expected:
        raise ValueError('Historical experiment dependency changed: ' + _name)


def scoped_request(facts, cards, instance, site):
    """Original request helper, local to this historical experiment."""
    return {"mode": "development_preview", "project": "Poppy", "data_kind": "local_review",
            "population": "adult", "body_site": site, "product_instance_id": instance,
            "facts": facts, "card_ids": cards}

BUDGET = 4
# One confirmed morning routine and the evening wash on the same day.
# Shared keys refer to the same product/event. Dose is the SPF product's dose.
DOMAINS = {
    'method.friction': ('gentle', 'strong'),
    'method.drying': ('pat_gently', 'rubbing_strongly'),
    'cleansing.target_load': ('no_additional_removal_need', 'confirmed_removal_need', 'heavy_sweat'),
    'cleansing.repeat_wash': ('purpose_matched', 'habitual_without_reason'),
    'moisturizing.after_wash_delay': ('prompt_while_slightly_damp', 'until_completely_dry'),
    'skin.dryness': ('none', 'persistent'),
    'moisturizing.comfort': ('comfortable', 'unknown'),
    'sun.coverage_gaps': ('none', 'intentional_exposed_gaps', 'moisturizing_amount_insufficient_for_protection'),
    'dose.proxy_amount': ('according_to_label', 'deliberately_minimal'),
    'sun.outdoor_time': ('none', 'prolonged'),
    'sun.reapplication': ('none', 'matched_to_exposure_and_label'),
    'sun.sweat': ('none', 'yes'),
}
FIELDS = tuple(DOMAINS)
CARDS = {
    'B-C02': ('method.friction', 'method.drying'),
    'B-C05': ('cleansing.target_load', 'cleansing.repeat_wash'),
    'B-M01': ('moisturizing.after_wash_delay', 'skin.dryness'),
    'B-M03': ('sun.coverage_gaps', 'skin.dryness', 'moisturizing.comfort'),
    'B-P02': ('sun.coverage_gaps', 'dose.proxy_amount', 'sun.outdoor_time'),
    'B-P03': ('sun.outdoor_time', 'sun.reapplication', 'sun.sweat'),
}
TARGETS = {'B-C02':'evening:cleanser', 'B-C05':'evening:cleanser', 'B-M01':'evening:lotion',
           'B-M03':'morning:moisturizing_sunscreen', 'B-P02':'morning:moisturizing_sunscreen',
           'B-P03':'morning:moisturizing_sunscreen'}
# Confirmed context. No separate product goal, towel/water exposure, eye discomfort,
# special label or individual instructions in ordinary scenarios.
CONSTANTS = {
    'B-C02': {'method.tools':'hands'},
    'B-M01': {'method.current_routine':'moisturizing_function_used'},
    'B-M03': {'method.current_routine':'moisturizing_function_used'},
    'B-P03': {'sun.window_context':'none_reported', 'sun.water_contact':'none', 'sun.towel_contact':'no'},
}
ENGINE = PreviewEngine()
SIGNATURES = {}


@lru_cache(None)
def evaluate(card, values):
    """Return only a sourced KB outcome supported by actually supplied facts."""
    facts = dict(CONSTANTS.get(card, {}))
    facts.update({f:v for f,v in zip(CARDS[card], values) if v not in (None, 'unknown')})
    # Same confirmed-use derivation as RoutineDecision.inspect for B-M01.
    if card == 'B-M01' and facts.get('skin.dryness') == 'persistent' and facts.get(
            'moisturizing.after_wash_delay') == 'until_completely_dry':
        facts['method.current_routine'] = 'moisturizing_needed'
    obs = {k:dict(value=v, state='known', source='synthetic_fixture', reference=TARGETS[card]+':'+k)
           for k,v in facts.items()}
    req = scoped_request(obs, [card], TARGETS[card], 'face')
    req['data_kind'] = 'synthetic'
    row = ENGINE.evaluate(req)['results'][0]
    if row['comparison_status'] == 'unknown':
        return None
    assert row['sources']
    signature = (row['comparison_status'], tuple(row['action_types']), row['recommendation_text'])
    # Identical visible guidance on this card counts once across equivalent branches.
    label = card+':'+signature[0]+':'+sha256(repr(signature).encode()).hexdigest()[:8]
    SIGNATURES[label] = signature
    return label


@lru_cache(None)
def inspect(card, values):
    """Certify observed outcome against all completions of the declared field schema."""
    fields = CARDS[card]
    possible = [DOMAINS[f] if v is None else (v,) for f,v in zip(fields, values)]
    outcomes = {evaluate(card, complete) for complete in product(*possible)}
    observed = evaluate(card, values)
    if len(outcomes) == 1 and observed in outcomes:
        return observed, ()
    # Eliminate fields which could neither distinguish outcomes nor supply
    # missing evidence. All comparisons use schema possibilities, not case answers.
    eligible = []
    for idx, (field, val) in enumerate(zip(fields, values)):
        if val is not None:
            continue
        rest = possible.copy()
        rest[idx] = (None,)
        for completion in product(*rest):
            results = {evaluate(card, completion[:idx]+(a,)+completion[idx+1:])
                       for a in (None, *possible[idx])}
            if len(results) > 1:
                eligible.append(field)
                break
    return None, tuple(eligible)


def reveal(known, field, value):
    known[field] = value
    if field == 'cleansing.target_load' and value == 'heavy_sweat':
        # The target-load question explicitly refers to heavy sweating AFTER
        # today's SPF application. No reverse inference from sweat to wash need.
        assert known.get('sun.sweat', 'yes') == 'yes'
        known['sun.sweat'] = 'yes'


def cases():
    # Combine distinct answer patterns. Split full routine families BEFORE
    # expanding the different starting observation masks.
    cleansers = list(product(*[DOMAINS[f] for f in FIELDS[:4]]))
    moisturizers = list(product(*[DOMAINS[f] for f in FIELDS[4:7]]))
    sunscreens = list(product(*[DOMAINS[f] for f in FIELDS[7:]]))
    families = [c+m+s for c,m,s in product(cleansers, moisturizers, sunscreens)
                if c[2] != 'heavy_sweat' or s[-1] == 'yes']
    Random(119).shuffle(families)
    views = [(), ('method.friction','skin.dryness','sun.outdoor_time'),
             ('cleansing.target_load','moisturizing.after_wash_delay','sun.coverage_gaps')]
    result = {'train':[], 'test':[]}
    for i, family in enumerate(families[:256]):
        truth = dict(zip(FIELDS, family))
        for j, view in enumerate(views):
            known = {}
            for field in view:
                reveal(known, field, truth[field])
            result['train' if i<192 else 'test'].append(dict(
                family=i, view=j, truth=truth, initial=known, safety=False))
        if i % 8 == 0:
            result['train' if i<192 else 'test'].append(dict(
                family=i, view=3, truth=truth, initial={}, safety=True))
    return result


def snapshot(known):
    outcomes, candidates = {}, {}
    for card, fields in CARDS.items():
        value, eligible = inspect(card, tuple(known.get(f) for f in fields))
        if value is not None:
            outcomes[card] = value
        for field in eligible:
            candidates.setdefault(field, []).append(card)
    return outcomes, candidates
