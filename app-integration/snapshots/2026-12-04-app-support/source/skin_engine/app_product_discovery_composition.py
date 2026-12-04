"""Add discovery outside the KB module fingerprint, preserving saved review replay."""
from .kb_preview.member_http import compose_code_policy_candidate_app, KbMemberCandidateDispatcher
from .app_product_discovery_route import compose_product_discovery_route, discovery_policy
from .app_public_dispatch import _identity


class ProductDiscoveryDispatcher(KbMemberCandidateDispatcher):
    @staticmethod
    def _route_contract():
        routes, identity = KbMemberCandidateDispatcher._route_contract()
        p, enabled = discovery_policy()
        if enabled:
            row = p['route']; key = (row['method'], row['path'])
            if key in routes:
                raise ValueError('discovery route collision')
            routes[key] = row['operation']
        return routes, _identity([identity, p])


def compose_discovery_app(**kwargs):
    app = compose_code_policy_candidate_app(**kwargs)
    bridge = kwargs['bridge']

    def search_existing(query):
        result = bridge.search(query)
        return [dict(id=p['product_id'], brand=p['brand'], name=p['name'], option=p['option'],
            evidenceStatus=p['ingredient_evidence_status'], matchSource='catalog',
            **({'category': p['category']} if p.get('category') else {}),
            **({'sourceUrl': p['source_url'], 'provenanceHash': p['provenance_hash']} if p.get('source_url') else {}),
            **({'ingredientDisclosure': {'text': p['ingredient_disclosure']['text'], 'observedAt': p['ingredient_disclosure']['observed_at']}}
               if p.get('ingredient_disclosure') else {})) for p in result['candidates']]

    routes = dict(app._routes)
    routes.update(compose_product_discovery_route(context=kwargs['context'], client_factory=kwargs['client_factory'], search_existing=search_existing))
    return ProductDiscoveryDispatcher(context=kwargs['context'], routes=routes)
