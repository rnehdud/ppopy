from copy import deepcopy
import pytest

from skin_engine.kb_preview.acceptance_reconciliation import run, check
from skin_engine.kb_preview.audit import run as historical


@pytest.fixture(scope='module')
def report():
    return run()


def test_current_five_keep_all_original_facts_and_explicit_expectations(report):
    assert report['passed'] == report['total'] == 5
    assert report['kb_version'] == '0.6.2-draft'
    original = {r['id']:r for r in historical()['scenarios']}
    assert {r['id'] for r in report['cases']} == {'T17','T20','T37','T45','V06-T04'}
    for row in report['cases']:
        assert row['original_facts'] == original[row['id']]['original_facts']
        assert row['original_expectation'] == original[row['id']]['original_expectation']
        assert row['failures'] == []


@pytest.mark.parametrize('case_index', range(5))
@pytest.mark.parametrize('mutation', ['status','actions','aggregate','replacement'])
def test_reconciliation_rejects_incorrect_results_even_for_known_ids(report, case_index, mutation):
    case = report['cases'][case_index]
    output = deepcopy(case['result'])
    if mutation == 'status':
        output['results'][0]['comparison_status'] = 'invented'
    elif mutation == 'actions':
        output['results'][0]['action_types'].append('invented_product_bonus')
    elif mutation == 'aggregate':
        output['aggregate_comparison'] = 'invented'
    else:
        output['results'][0]['automatic_product_replacement'] = True
    assert check(case['current_expectation'], output)


def test_manufacturer_alignment_cannot_be_expanded_to_product_quality(report):
    case = next(r for r in report['cases'] if r['id']=='T20')
    output = deepcopy(case['result'])
    output['results'][0]['comparison_scope'] = 'finished_product_quality'
    assert check(case['current_expectation'], output) == ['B-P07:comparison_scope']
