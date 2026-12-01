"""Prevent invented UI enums and unintended symptoms in stable personas."""
import random
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.slm_context_human_batch import HumanChoices


def test_dry_person_does_not_invent_unavailable_skin_state_or_claim_none():
    person=HumanChoices(random.Random(9),'dry')
    assert person.choose('preview.skin_state',['none','bumps','irritated','unknown'],0)=='unknown'
    assert person.choose('r1~evening|skin.dryness',['none','persistent','unknown'],0)=='persistent'


def test_stable_person_never_randomly_gets_persistent_pain_from_a_fallback():
    for seed in range(20):
        person=HumanChoices(random.Random(seed),'stable')
        for visit in range(3):
            assert person.choose('r1~evening|moisturizing.comfort',
                ['comfortable','persistent_pain','persistent_stinging','unknown'],visit)=='comfortable'


def test_person_keeps_identity_focus_and_limits_change_to_a_declared_habit():
    person=HumanChoices(random.Random(42),'friction')
    focus=[person.choose('preview.comfort_focus',['r1~morning','r2~evening','unknown'],v) for v in range(3)]
    assert len(set(focus))==1
    assert [person.choose('r1~morning|method.friction',['gentle','strong','unknown'],v) for v in range(3)]==['strong','gentle','gentle']
    assert [person.choose('r1~morning|context.product_discomfort',['ordinary','exception','unknown'],v) for v in range(3)]==['ordinary']*3


def test_undisclosed_or_unmapped_fact_stays_unknown():
    person=HumanChoices(random.Random(8),'stable')
    assert person.choose('product.ph',['5.5','7','unknown'],0)=='unknown'
    assert person.choose('r1~evening|new_unmapped_symptom',['persistent_pain','unknown'],0)=='unknown'
