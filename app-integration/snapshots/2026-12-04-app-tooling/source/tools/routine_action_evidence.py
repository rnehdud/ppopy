"""Independent action-to-reference review, used only AFTER retrieval for silver labels."""
from routine_session_targets import FACE, MOIST, SUN


def reviewed_refs(row, advice):
    answers = {q['id']: q['answer'] for q in row['source']['questions']}
    scoped = {k: answers.get(k) for k in advice.facts}
    if advice.references == SUN and '약 2시간' in advice.text:
        # These passages explicitly cover reapplication during ongoing outdoor exposure.
        return ('ref:sun_protection-016','ref:sun_protection-013','ref:sun_protection-023')
    if advice.references in (FACE, MOIST, SUN):
        if advice.references == SUN and any(k.endswith('sun.reapplication') for k in scoped):
            return (*SUN, 'ref:sun_protection-013')
        return advice.references
    for key, answer in scoped.items():
        if key.endswith('skin.dryness_application_response'):
            if answer in ('irritated','uncomfortable'):
                return ('ref:storage_label-103',)
            if answer in ('started','increased'):
                roles = {role for p in row['request']['product_evidence'] if p['product_id'] in advice.products
                         and p['status']=='verified' and p['formula_verified'] for role in p['care_roles']}
                if 'retinoid' in roles:
                    return ('ref:storage_label-101',)
                if roles & {'aha_exfoliating','bha_exfoliating','pha_exfoliating','lha_exfoliating'}:
                    return ('ref:storage_label-102',)
        elif key.endswith('layered_pair') and answer == 'yes':
            return ('ref:storage_label-102',)
        elif key.startswith('product_comfort:') and answer == 'yes':
            return ('ref:storage_label-103',)
        elif key == 'breakout_focus' and answer == 'contact':
            return ('ref:storage_label-104',)
        elif key.startswith('removal_method:') and answer in ('water','foam','milk','water_rinse'):
            return ('ref:cleansing-001',)
    return ()
