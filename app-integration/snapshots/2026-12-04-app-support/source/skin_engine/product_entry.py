"""Versioned baseline facts; no new medical rules or learned action policy."""
import re
from .config_loader import load


def validate_context(context, product_ids):
    """Closed observations, with recent changes independent of current frequency."""
    config = load('product_entry_flow')
    contract = config['context_contract']
    fields = set(contract['followup_values'])
    if not isinstance(context, dict) or set(context) != fields | {'version', 'recent_products', 'answered'}:
        raise ValueError('invalid observation context')
    if context['version'] != contract['version']:
        raise ValueError('unsupported observation context')
    for field, values in contract['followup_values'].items():
        if not isinstance(context[field], str) or context[field] not in set(values) | set(config['missing_values']):
            raise ValueError('invalid follow-up state')
    answered = context['answered']
    if not isinstance(answered, list) or any(not isinstance(q, str) for q in answered) or len(answered) != len(set(answered)) or set(answered) - set(contract['followup_order']):
        raise ValueError('invalid answered questions')
    recent = context['recent_products']
    if not isinstance(recent, dict) or set(recent) - set(product_ids):
        raise ValueError('recent history must reference confirmed products')
    for record in recent.values():
        if not isinstance(record, dict) or set(record) != {'previous_days_per_week', 'newly_started'}:
            raise ValueError('invalid recent product history')
        days = record['previous_days_per_week']
        if not (type(days) is int and days in config['frequency_days']) and not (isinstance(days, str) and days in config['missing_values']):
            raise ValueError('invalid previous frequency')
        if not isinstance(record['newly_started'], str) or record['newly_started'] not in {'yes', 'no'} | set(config['missing_values']):
            raise ValueError('invalid new-use history')
    return context


def followup_questions(observation):
    """Information collection only; explicit unknown answers are not re-asked."""
    if observation['discomfort'] != 'yes':
        return []
    context = observation.get('context', {})
    values = {**context, **(observation.get('details') or {})}
    return [q for q in load('product_entry_flow')['context_contract']['followup_order']
            if values.get(q, 'not_asked') in {'not_asked', 'unknown'}
            and q not in context.get('answered', [])]


def observation_requires_abstention(observation):
    """Hold insufficient observations without inventing an X0 action verdict."""
    missing = set(load('product_entry_flow')['missing_values'])
    if observation['discomfort'] in missing - {'not_asked'}:
        return True
    if any(p['days_per_week'] in missing for p in observation['products']):
        return True
    # Optional Q04 remains optional; separate existing safety questions remain.
    if observation['discomfort'] != 'yes':
        return False
    values = {**observation.get('context', {}), **(observation.get('details') or {})}
    return any(values.get(q, 'not_asked') in missing for q in
               load('product_entry_flow')['context_contract']['followup_order'])


def exact_resolution_candidate(name, catalog):
    """An identity hint only; a unique full name never auto-confirms a SKU."""
    normalize = lambda text: " ".join(text.casefold().split())
    query = normalize(name)
    matches = []
    for entry in catalog['products']:
        product = entry['product']
        labels = [product.get('name', '')]
        labels.append(' '.join([product.get('brand', ''), product.get('name', '')]))
        if query and query in {normalize(label) for label in labels}:
            matches.append(product['product_id'])
    return matches[0] if len(matches) == 1 else None


def validate_observation(value, product_ids):
    config = load('product_entry_flow')
    if not isinstance(value, dict) or set(value) not in ({'version', 'products', 'discomfort', 'details'}, {'version', 'products', 'discomfort', 'details', 'context'}):
        raise ValueError('invalid routine observation fields')
    if value['version'] != config['version']:
        raise ValueError('unsupported routine observation version')
    products = value['products']
    if not isinstance(products, list) or len(products) > config['maximum_products']:
        raise ValueError('invalid product frequency list')
    ids = []
    for product in products:
        if not isinstance(product, dict) or set(product) != {'product_id', 'days_per_week'}:
            raise ValueError('invalid baseline product')
        ids.append(product['product_id'])
        frequency = product['days_per_week']
        if not (type(frequency) is int and frequency in config['frequency_days']) and frequency not in config['missing_values']:
            raise ValueError('invalid frequency; unknown must remain explicit')
    if ids != product_ids or len(set(ids)) != len(ids):
        raise ValueError('frequency must match confirmed product order exactly')
    if value['discomfort'] not in config['discomfort_answers']:
        raise ValueError('invalid discomfort answer')
    details = value['details']
    if value['discomfort'] == 'yes':
        if not isinstance(details, dict) or set(details) != {'timing', 'ongoing'}:
            raise ValueError('conditional details required')
        if details['timing'] not in ({'recent', 'earlier'} | set(config['missing_values'])) or details['ongoing'] not in ({'yes', 'no'} | set(config['missing_values'])):
            raise ValueError('invalid conditional details')
    elif details is not None:
        raise ValueError('irrelevant conditional detail must not be retained')
    if 'context' in value:
        validate_context(value['context'], product_ids)
    return value


def validate_event(payload):
    config = load('product_entry_flow')
    if not isinstance(payload, dict) or set(payload) - {'event', 'question_id'} or 'event' not in payload:
        raise ValueError('event payload not allowed')
    if payload['event'] not in config['events']:
        raise ValueError('unknown event')
    if 'question_id' in payload and payload['question_id'] not in config['question_ids']:
        raise ValueError('unknown question')
    return payload


def validate_draft(value):
    config = load('product_entry_flow')
    if not isinstance(value, dict) or set(value) not in ({'phase','selected','frequencies','discomfort','timing','ongoing'}, {'phase','selected','frequencies','discomfort','timing','ongoing','context'}):
        raise ValueError('invalid draft fields')
    if value['phase'] not in {'products','routine','personalization'} or not isinstance(value['selected'],list) or len(value['selected'])>config['maximum_products']:
        raise ValueError('invalid draft phase/products')
    ids=[]
    for product in value['selected']:
        if not isinstance(product,dict) or set(product)-{'id','brand','name','option','evidenceStatus','matchSource','sourceUrl','provenanceHash'} or not {'id','brand','name','option'}<=set(product):
            raise ValueError('invalid draft product')
        if any(not isinstance(v,str) or len(v)>300 for v in product.values()):
            raise ValueError('invalid draft product value')
        if product.get('matchSource') not in {None,'catalog','public_web','manual'}:
            raise ValueError('invalid product match source')
        if product.get('matchSource') == 'public_web':
            if not product.get('sourceUrl','').startswith('https://') or not re.fullmatch(r'[0-9a-f]{64}',product.get('provenanceHash','')):
                raise ValueError('invalid public web provenance')
        ids.append(product['id'])
    if len(set(ids))!=len(ids) or not isinstance(value['frequencies'],dict) or set(value['frequencies'])-set(ids):
        raise ValueError('invalid draft frequency ids')
    allowed_frequencies = {''} | {str(n) for n in config['frequency_days']} | set(config['missing_values'])
    if any(v not in allowed_frequencies for v in value['frequencies'].values()):
        raise ValueError('invalid draft frequency')
    if value['discomfort'] not in load('product_entry_flow')['discomfort_answers'] or value['timing'] not in ({'recent','earlier'} | set(config['missing_values'])) or value['ongoing'] not in ({'yes','no'} | set(config['missing_values'])):
        raise ValueError('invalid draft experience')
    if 'context' in value:
        validate_context(value['context'], ids)
    return value
