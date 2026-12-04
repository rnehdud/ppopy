"""Public event/parent/retention domain over an original public record store."""
from copy import deepcopy
import hashlib
from .app_public_loop_store import PublicLoopEnvelopeRecordStore
from .miray_closed_loop_domain_test import _DomainLoopStore
from .miray_closed_loop import _json
from .config_loader import load


def _policy(records):
    p=load('app_public_loop_domain_review')
    expected=dict(version='1.0.0-public-loop-domain-20261020',scope='public_service_event_domain_not_TEST_or_research',
        event_schema_version='poppy-public-loop-event-v1',domain_policy='miray_closed_loop',max_payload_bytes=65536,
        max_envelope_bytes=66048,max_parent_graph_records=168,terminal_fresh_requires_original_full_input_adapter=True,
        automatic_recompute=False,automatic_improvement_judgment=False)
    if p!=expected or _json(p)!=_json(expected):raise PermissionError('reviewed public event domain required')
    # Root domain flags describe the held legacy entry points. Public authority
    # comes only from this original record store; never turn those flags on.
    domain=load(p['domain_policy'])
    if any(domain['flags'].values()):raise PermissionError('legacy domain activation cannot authorize public work')
    return p,_json([p,domain,records.digest,load('miray_closed_loop_terminal_promotion_review')])


class PublicDomainLoopStore(_DomainLoopStore):
    def __init__(self,records):
        if type(records) is not PublicLoopEnvelopeRecordStore:
            raise TypeError('original public encrypted record store required')
        records._gate();self.records=records;self._original_records=records
        p,snapshot=_policy(records);self.config=deepcopy(p);self._snapshot=snapshot
        self.digest=hashlib.sha256(snapshot).hexdigest();self._gate()

    def _gate(self):
        if self.records is not self._original_records:raise PermissionError('original public record store changed')
        self.records._gate();p,snapshot=_policy(self.records)
        if snapshot!=self._snapshot or _json(self.config)!=_json(p) or self.digest!=hashlib.sha256(snapshot).hexdigest():
            raise PermissionError('public event contract changed')
