"""Exact historical auth12 replay only; never selects policy for a new turn.

The four frozen copies originate in acknowledged source 77ab9a55. Only relative
module/policy locators differ. Existing encrypted admissions are accepted only
when member_completion reproduces their original result digest in full.
"""
from .historical_auth12_bridge import AppBridge
from . import historical_auth12_dialogue as historical_dialogue

AUTH12_EVALUATION='1212b62d57ac770b8abaae4120e0fc37bc0f6d9f4c01e9f664f23f6c85f1547d'

class HistoricalBridge(AppBridge):
    def implementation_fingerprint(self):
        return AUTH12_EVALUATION

    def evaluate(self,doc):
        result=super().evaluate(doc)
        result['_historical_summary_absent']=True
        return result

    def validate(self,doc):
        # Retain the current public catalog and population boundary rather than
        # falling back to the less restrictive development-preview validator.
        self._public_validator(doc)
        if self._public_scope is not None and not self._public_scope(doc):
            raise ValueError('Original public population boundary required')

def historical_bridge(current):
    # Public release bridges carry a package-validated catalog. Local preview
    # fixtures and arbitrary engines do not gain an equivalence claim here.
    from .release_catalog import ReleaseCatalogBridge
    if not isinstance(current,ReleaseCatalogBridge):
        return None
    replay=HistoricalBridge.__new__(HistoricalBridge)
    replay.__dict__.update(current.__dict__)
    from .historical_auth18_replay import bind_v060
    bind_v060(replay,current)
    replay._public_validator=current.validate
    replay._public_scope=getattr(current,'supports_member_document',None)
    return replay
