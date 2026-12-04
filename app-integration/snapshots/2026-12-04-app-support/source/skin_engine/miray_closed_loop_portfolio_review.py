"""Same-transaction portfolio read for the disabled synthetic loop review.

The existing portfolio is an input record, not proof of use. Bottle identities
come only from the authorized fixed snapshot and explicit actual-action events.
Unknown additions never acquire a made-up bottle ID. No schema, grants, public
route, KMS adapter or onboarding-instance issuer is introduced here.
"""
from copy import deepcopy

from .app_account_postgres import _rows
from .app_history import _ref
from .app_routine_portfolio import CONTRACT_VERSION, validate_portfolio
from .config_loader import load
from .miray_closed_loop import _json, _time
from .miray_closed_loop_postgres import ReviewPostgresClosedLoopStore


def _read_locked_portfolio(store, authority, transaction_id, baseline):
    """Internal exact portfolio row under the existing save advisory lock."""
    config = load('miray_closed_loop_portfolio')
    if (config['enabled'] is not False
            or config['unknown_instance_policy'] != 'require_explicit_evidence'
            or any(config[k] is not False for k in ('portfolio_edit_confirms_actual_use',
                'purchase_click_confirms_repurchase', 'onboarding_instance_issuer_enabled'))):
        raise PermissionError('portfolio reader activation is not approved')
    account = authority[0]
    _ref(account, 'account')
    if not isinstance(transaction_id, str) or not transaction_id:
        raise ValueError('existing authorized transaction required')
    store.execute('SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))',
        {'lock_key': 'portfolio:' + account}, transaction_id=transaction_id)
    rows = _rows(store.execute('''SELECT contract_version,revision,payload
        FROM service.app_routine_portfolio WHERE account_ref=:account_ref FOR SHARE''',
        {'account_ref': account}, transaction_id=transaction_id, formatted=True))
    if len(rows) > 1:
        raise ValueError('portfolio integrity failure')
    if rows:
        row = rows[0]
        if type(row['revision']) is not int or row['revision'] < baseline['portfolio_revision']:
            raise ValueError('portfolio revision regressed')
        if (not isinstance(row['payload'], dict)
                or row['contract_version'] != row['payload'].get('version')
                or len(_json(row['payload'])) > config['max_portfolio_bytes']):
            raise ValueError('bounded consistent portfolio row required')
        portfolio = validate_portfolio(deepcopy(row['payload']))
        revision = row['revision']
    else:
        # Disappearance of an existing row is not a user-confirmed removal.
        if baseline['portfolio_revision'] != 0 or baseline['portfolio']['products']:
            raise ValueError('previously stored portfolio is missing')
        portfolio = {'version': CONTRACT_VERSION, 'products': [], 'periods': {'am': [], 'pm': []}}
        revision = 0

    return {'portfolio_revision': revision, 'portfolio': portfolio}


def project_usage_instances(episode, portfolio):
    """Pure bottle continuity from original registration and explicit actions."""
    baseline = episode['state']['payload']
    instances = deepcopy(baseline['usage_instances'])
    used_instances = set(instances.values())
    changed_products = set()
    actions = sorted(episode['actual_actions'],
        key=lambda e: (_time(e['payload']['effective_from']), _time(e['collected_at']), e['ref']))
    for event in actions:
        action = event['payload']
        before, after = action['before'], action['after']
        targets = {x['product_id'] for x in (before, after) if x is not None}
        # Event before fields are anchored to the original decision, so two
        # overlapping confirmations cannot be silently treated as a chain.
        if targets & changed_products:
            raise ValueError('ambiguous overlapping actual-use confirmations')
        changed_products.update(targets)
        if before is not None:
            if instances.get(before['product_id']) != before['usage_instance_ref']:
                raise ValueError('actual-use identity differs from fixed snapshot')
            del instances[before['product_id']]
        if after is not None:
            new_instance = after['usage_instance_ref']
            same = before is not None and new_instance == before['usage_instance_ref']
            if (not same and new_instance in used_instances) or new_instance in instances.values():
                raise ValueError('a bottle identity cannot be reused for another action')
            instances[after['product_id']] = new_instance
            used_instances.add(new_instance)

    ids = {p['id'] for p in portfolio['products']}
    if ids - instances.keys():
        raise ValueError('explicit usage-instance evidence required for added or replaced products')
    return {p['id']: instances[p['id']] for p in portfolio['products']}


class ReviewPostgresLoopPortfolioReader:
    def __init__(self, store, *, decision_ref, deployment_context):
        self.config = deepcopy(load('miray_closed_loop_portfolio'))
        if (type(store) is not ReviewPostgresClosedLoopStore
                or deployment_context != self.config['deployment_context']
                or self.config['enabled'] is not False):
            raise PermissionError('disabled synthetic portfolio reader only')
        _ref(decision_ref, 'decision')
        self.store = store
        self.decision_ref = decision_ref

    def _review_only(self):
        current = load('miray_closed_loop_portfolio')
        if (current['enabled'] is not False or current['version'] != self.config['version']
                or any(load('miray_closed_loop')['flags'].values())):
            raise PermissionError('portfolio reader activation is not approved')

    def __call__(self, *, authority, transaction_id):
        """Internal callback, only inside the store's authorized transaction.

        Shares the exact advisory lock used by portfolio.save, including the
        missing-row case. Does not open a nested transaction or retain authority.
        """
        self._review_only()
        episode = self.store._episode(authority, transaction_id, self.decision_ref)
        baseline = episode['state']['payload']
        current = _read_locked_portfolio(self.store, authority, transaction_id, baseline)
        portfolio, revision = current['portfolio'], current['portfolio_revision']

        instances = project_usage_instances(episode, portfolio)

        # A removed product stays in its original snapshot. Current portfolio
        # omission alone never creates a product_removed action.
        result = {'portfolio_revision': revision, 'portfolio': portfolio,
                  'usage_instances': {p['id']: instances[p['id']] for p in portfolio['products']}}
        if len(_json(result)) > self.store.config['max_payload_bytes']:
            raise ValueError('bounded portfolio snapshot required')
        self._review_only()
        return result
