"""Further spec-backed cases, separate from unchanged original acceptance inputs."""
from copy import deepcopy
import pytest
from skin_engine.kb_preview import PreviewEngine
from skin_engine.kb_preview.audit import request
from skin_engine.kb_preview.filter_properties import classify_filters


def duration_case(duration,**additional):
    return request({'dose.contact_time':duration,'product.type':'ordinary_rinse_off_cleanser',
                    'product.instructions':'no_special_duration',**additional},['B-C03'])


def test_minutes_report_needs_actual_contact_behavior_in_v062():
    q=duration_case({'reported_pattern':'several_minutes_before_rinsing','phase':'before_rinsing'})
    out=PreviewEngine().evaluate(q)
    assert out['results'][0]['comparison_status']=='unknown'
    assert 'range_seconds' not in q['facts']['dose.contact_time']['value']
    assert [q['field'] for q in out['questions']]==['method.cleanser_contact_mode']
    assert 'suggest_behavior_change' not in out['results'][0]['action_types']


def test_numeric_time_does_not_override_explicit_contact_behavior():
    q=duration_case({'reported_pattern':'several_minutes_before_rinsing','phase':'before_rinsing','range_seconds':[20,40]})
    engine=PreviewEngine();out=engine.evaluate(q)
    assert out['results'][0]['comparison_status']=='unknown'
    assert [q['field'] for q in out['questions']]==['method.cleanser_contact_mode']
    answers=request({'method.cleanser_contact_mode':'spread_then_rinse'})['facts']
    updated,final=engine.answer(q,answers)
    assert final['results'][0]['comparison_status']=='aligned'
    assert updated['facts']['dose.contact_time']==q['facts']['dose.contact_time']


@pytest.mark.parametrize('duration,extra,status',[
 ({'reported_pattern':'several_minutes_before_rinsing','phase':'whole_shower'},{},'unknown'),
 ({'reported_pattern':'several_minutes_before_rinsing','phase':'before_rinsing'},{'product.instructions':'specific_contact_time'},'exception'),
 ({'reported_pattern':'several_minutes_before_rinsing','phase':'before_rinsing','range_seconds':[50,80]},{},'unknown'),
 ({'reported_pattern':'a_while','phase':'before_rinsing'},{},'unknown'),
])
def test_qualitative_duration_scope_and_boundary_still_apply(duration,extra,status):
    assert PreviewEngine().evaluate(duration_case(duration,**extra))['results'][0]['comparison_status']==status


def complete_filter():
    return {'filter_id':'SYNTHETIC-ONLY','reviewed_by':'test fixture','reviewed_on':'synthetic-date',
            'solubility_source_ids':['SYNTHETIC-SOURCE'],'size_classification_version':'synthetic-v1',
            'relative_size_tag':'higher_relative_reviewed','relative_size_tag_basis':'Fixture tag, not a numeric cutoff',
            'oil_solubility_class':'oil_soluble_under_reported_conditions','oil_solubility_conditions':'Synthetic conditions',
            'particle_or_dispersion_form':'molecular_dissolution','molecular_mass_g_mol':123,
            'molecular_mass_source_ids':['SYNTHETIC-SOURCE']}


@pytest.mark.parametrize('field',['reviewed_on','reviewed_by','solubility_source_ids','size_classification_version',
                                  'relative_size_tag_basis','oil_solubility_conditions','molecular_mass_g_mol','molecular_mass_source_ids'])
def test_molecular_profile_requires_its_evidence_not_just_category_labels(field):
    record=complete_filter();record.pop(field)
    assert classify_filters(['SYNTHETIC-ONLY'],[record])['profile']=='unclassified'


@pytest.mark.parametrize('field,value',[
 ('oil_solubility_class','not_a_KB_category'),('relative_size_tag','large'),
 ('particle_or_dispersion_form','nanoparticle_guess'),('molecular_mass_g_mol',float('nan')),
 ('molecular_mass_g_mol',True),('molecular_mass_g_mol',-1),
])
def test_invalid_filter_properties_do_not_become_reviewed_other_profile(field,value):
    record=complete_filter();record[field]=value
    assert classify_filters(['SYNTHETIC-ONLY'],[record])['profile']=='unclassified'


def test_particulate_route_does_not_require_molecular_mass_ranking():
    record=complete_filter();record.update(particle_or_dispersion_form='particulate_dispersion',relative_size_tag='not_applicable',oil_solubility_class='unknown')
    record.pop('molecular_mass_g_mol');record.pop('molecular_mass_source_ids')
    assert classify_filters(['SYNTHETIC-ONLY'],[record])['profile']=='alternative_particulate_path'


@pytest.mark.parametrize('field,value',[
 ('sun.sweat','maybe'),('sun.water_contact','not_sure'),
 ('sun.outdoor_time',{'duration_minutes':30}),('sun.outdoor_time',None),
])
def test_uninterpreted_exposure_is_not_assumed_to_fit_protection(field,value):
    facts={'product.spf':50,'product.uva':'broad_spectrum_confirmed','sun.outdoor_time':'prolonged',
           'sun.sweat':'no','sun.water_contact':'no'}
    facts[field]=value
    out=PreviewEngine().evaluate(request(facts,['B-P01']))
    assert out['results'][0]['comparison_status']=='unknown'
    assert any(q['field']==field for q in out['questions'])


def test_activity_matched_water_label_does_not_fill_missing_other_exposure():
    q=request({'product.spf':50,'product.uva':'broad_spectrum_confirmed','sun.water_contact':'yes',
               'product.water_resistance':'label_matched_to_activity'},['B-P01'])
    assert PreviewEngine().evaluate(q)['results'][0]['comparison_status']=='unknown'


@pytest.mark.parametrize('field,value',[
 ('storage.expiry','confirmed_expired'),('storage.pao','confirmed_exceeded'),
 ('commerce.authenticity_concern','specific_concern'),('storage.sensory_change','new_odor_and_texture'),
])
def test_local_trial_respects_own_quality_exception_without_other_card_selector(field,value):
    q=request({'introduction.local_trial':'performed_per_label_no_reaction',field:value},['B-G11'])
    result=PreviewEngine().evaluate(q)['results'][0]
    assert result['comparison_status']=='exception'
    assert result['action_types']==['defer_specific_recommendation']
    assert field in result['observations']


def test_absent_ingredient_source_is_unknown_not_contradictory():
    from skin_engine.kb_preview.products import load_export,DEFAULT_SNAPSHOT,join_products,product_observations
    snapshot=load_export(DEFAULT_SNAPSHOT)
    table=snapshot['tabs']['사람_기본']['values'];headers=table[0]
    table[1][headers.index('전성분원문')]=''
    table[1][headers.index('전성분확인상태')]='미확인'
    product=join_products(snapshot)['products'][0]
    observations=product_observations(product)
    assert observations['product.inci']['state']=='unknown'
    assert observations['product.fragrance']['state']=='unknown'
    q=request({},['B-G01']);q['facts']=observations
    assert PreviewEngine().evaluate(q)['results'][0]['comparison_status']=='unknown'


@pytest.mark.parametrize('extra,field',[
 ({'product.uva':'PA++++'},'product.uva'),
 ({'sun.water_contact':'yes','product.water_resistance':'unreviewed_claim'},'product.water_resistance'),
])
def test_uninterpreted_label_requests_product_evidence_not_user_measurement(extra,field):
    facts={'product.spf':50,'product.uva':'broad_spectrum_confirmed','sun.outdoor_time':'prolonged','sun.sweat':'no','sun.water_contact':'no',**extra}
    out=PreviewEngine().evaluate(request(facts,['B-P01']))
    assert out['results'][0]['comparison_status']=='unknown'
    assert any(q['field']==field for q in out['results'][0]['evidence_requests'])
    assert not any(q['field']==field for q in out['questions'])
