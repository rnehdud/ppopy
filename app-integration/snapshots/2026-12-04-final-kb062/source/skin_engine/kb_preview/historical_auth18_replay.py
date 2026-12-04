"""Replay pre-behavior admissions only, with exact original digest verification.

The current code keeps the unflagged question/projection branches unchanged.
These identities are from the acknowledged auth18 resources and its local
source checkpoint. New documents cannot select this recovery bridge.
"""
from .release_catalog import ReleaseCatalogBridge
from copy import copy
import json
from pathlib import Path


def bind_v060(replay, current):
    """Keep recovery on its original KB; an exact result digest is still required."""
    from .engine import PreviewEngine, LEGACY_KB
    replay.engine = copy(current.engine)
    replay.engine.legacy = PreviewEngine(LEGACY_KB)
    replay.engine.patch = {**current.engine.patch, 'base_sha256':replay.engine.legacy.sha}
    replay.app_policy = json.loads(Path(__file__).with_name('app_policy_v060.json').read_bytes())

IDENTITIES=('e2bfbac8e552face3aba614474a1e0a4496710c4fbec6f2586ed1235bc071371',
            'cf6c0e9cf6e56684cdca9b44fa0bc06c30389ad0486b0e730b5ca3ed4472edc0')
AUTH19_IDENTITIES=('f666257f08ae0b4b76142d3b5c449036f913ece6990636dda50bee950bc5fda8',
                   '3e3fdfcb0b5565f0bb8625a9f939075bc8562afa19c41f69b08d507f9ad95b5e')


class HistoricalBridge(ReleaseCatalogBridge):
    def implementation_fingerprint(self):return self._historical_fingerprint
    def validate(self,doc):
        self._public_validator(doc)
        if self._public_scope is not None and not self._public_scope(doc):raise ValueError('Original public population scope required')
    def evaluate(self,doc):
        if doc.get('behavior_guidance_version') not in (None,'poppy-behavior-guidance-v1'):raise ValueError('Historical documents only')
        self.validate(doc)
        result = super().evaluate(doc)
        result.pop('kb_version', None)  # This field was absent in the original sealed result.
        result['_historical_summary_absent'] = True
        return result


def bridges(current,doc):
    if not isinstance(current,ReleaseCatalogBridge) or doc.get('behavior_guidance_version') not in (None,'poppy-behavior-guidance-v1'):return []
    result=[]
    for identity in AUTH19_IDENTITIES if doc.get('behavior_guidance_version')=='poppy-behavior-guidance-v1' else IDENTITIES:
        b=HistoricalBridge.__new__(HistoricalBridge);b.__dict__.update(current.__dict__)
        bind_v060(b,current)
        b._public_validator=current.validate;b._public_scope=getattr(current,'supports_member_document',None);b._historical_fingerprint=identity
        result.append(b)
    return result
