"""Original request/transaction bound budget. No seed, SDK client or HTTP sender."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import uuid4
from threading import RLock

from .app_public_dispatch import PublicRequestOperation
from .app_public_data_api import PublicRequestDataApi
from .app_public_product_protocol import reservation_micro_usd, usage_micro_usd, _rules, _json


def protocol_sha256(*, now: datetime) -> str:
    return sha256(json.dumps(_rules(now),sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _utcnow():return datetime.now(timezone.utc)


class ProductBudgetUnavailable(ValueError):
    """Known capacity denial; not a replay instruction."""


@dataclass(frozen=True, repr=False)
class _Reservation:
    ticket: str
    amount: int
    owner: object = field(compare=False)
    attempt_units: int = 1

    def __repr__(self): return '<PublicProductReservation>'


class PublicProductBudget:
    """Only compose after original member admission; price/budget binding is separate.

    Requires the actual public account Data API port, including original origin,
    exact credentials, pause checks and COMMIT acknowledgements. This port alone
    never authorizes provider dispatch or proves provider usage authenticity.
    """
    def __init__(self, *, db, operation, budget_ref: str, clock=_utcnow):
        import re
        if (type(operation) is not PublicRequestOperation or operation._operation!='member_intake'
                or type(db) is not PublicRequestDataApi or db._operation is not operation or db._purpose!='account'
                or not callable(clock) or type(budget_ref) is not str or re.fullmatch(r'public-[a-z0-9-]{1,90}',budget_ref) is None):
            raise TypeError('original public intake account transaction required')
        operation.check();now=clock()
        self._db=db;self._operation=operation;self._ref=budget_ref
        self._pin=protocol_sha256(now=now);self._amount=reservation_micro_usd(now=now)
        self._reservation=None;self._attempted=False;self._clock=clock;self._lock=RLock();self._dispatch_started=False

    def __repr__(self): return '<PublicProductBudget>'

    def _mutation(self, sql, parameters):
        self._operation.check()
        if protocol_sha256(now=self._clock())!=self._pin:raise PermissionError('original product pricing changed')
        tx=self._db.begin()
        try:
            result=self._db.execute(sql,parameters,transaction_id=tx)
            # Strict scalar ACK before commit; uncertain mutation replies do not
            # permit a rollback/refund attempt through another adapter.
            rows=result.get('records') if type(result) is dict else None
            if (type(rows) is not list or len(rows)!=1 or type(rows[0]) is not list or len(rows[0])!=1
                    or type(rows[0][0]) is not dict or set(rows[0][0])!={'stringValue'}
                    or type(rows[0][0]['stringValue']) is not str):
                self._operation._quarantine();raise RuntimeError('budget scalar outcome unconfirmed')
            try:
                value=_json(rows[0][0]['stringValue'])
                if type(value) is not dict:raise ValueError()
            except Exception:
                self._operation._quarantine();raise RuntimeError('budget JSON outcome unconfirmed') from None
            self._operation.check();self._db.commit(tx)
            return value
        except Exception:
            # The transport quarantines unconfirmed SDK outcomes. Never issue
            # even rollback after that point; confirmed local failure may roll back.
            if not self._operation._uncertain:self._db.rollback(tx)
            raise

    def reserve(self, *, attempt_units=1):
        if type(attempt_units) is not int or attempt_units not in (1,2):raise ValueError('one text or two image/search units required')
        with self._lock:return self._reserve(attempt_units)

    def _reserve(self, attempt_units=1):
        if self._attempted:raise PermissionError('original reservation is not replayable')
        self._attempted=True;ticket=str(uuid4())
        function='reserve_photo' if attempt_units==2 else 'reserve'
        value=self._mutation('SELECT app_public_product_control.'+function+'(:budget,CAST(:ticket AS uuid),:pin)',
            dict(budget=self._ref,ticket=ticket,pin=self._pin))
        if value=={'status':'unavailable'}:raise ProductBudgetUnavailable('public product budget unavailable')
        expected=dict(status='reserved',ticket=ticket,amount=self._amount,protocol_sha256=self._pin)
        if value!=expected or type(value.get('amount')) is not int:
            self._operation._quarantine();raise RuntimeError('original budget reservation not confirmed')
        self._operation.check();self._reservation=_Reservation(ticket,self._amount,self,attempt_units)
        return self._reservation

    def require_pending_reservation(self, reservation):
        with self._lock:
            if (type(reservation) is not _Reservation or reservation is not self._reservation
                    or reservation.owner is not self or self._dispatch_started):
                raise PermissionError('original acknowledged pre-dispatch reservation required')
            self._operation.check()
            if protocol_sha256(now=self._clock())!=self._pin:raise PermissionError('original product pricing changed')

    def begin_provider_dispatch(self, reservation):
        with self._lock:
            if (type(reservation) is not _Reservation or reservation is not self._reservation
                    or reservation.owner is not self or self._dispatch_started):
                raise PermissionError('one original provider dispatch required')
            self._operation.check()
            if protocol_sha256(now=self._clock())!=self._pin:raise PermissionError('original product pricing changed')
            self._dispatch_started=True

    def cancel_before_dispatch(self, reservation):
        with self._lock:
            if (type(reservation) is not _Reservation or reservation is not self._reservation
                    or reservation.owner is not self or self._dispatch_started):
                raise PermissionError('only confirmed pre-dispatch cancellation allowed')
            self._reservation=None
            value=self._mutation('SELECT app_public_product_control.cancel_before_dispatch(:budget,CAST(:ticket AS uuid))',
                dict(budget=self._ref,ticket=reservation.ticket))
            if value!={'status':'cancelled','ticket':reservation.ticket,'charged':0} or type(value.get('charged')) is not int:
                self._operation._quarantine();raise RuntimeError('original pre-dispatch cancellation unconfirmed')

    def finish(self, reservation, *, completed_usage=None):
        with self._lock:return self._finish(reservation,completed_usage=completed_usage)

    def _finish(self, reservation, *, completed_usage=None):
        if type(reservation) is not _Reservation or reservation is not self._reservation or reservation.owner is not self:
            raise TypeError('same original unconsumed reservation required')
        self._operation.check()
        if not self._dispatch_started:raise PermissionError('provider dispatch has not started')
        inp=out=None
        if completed_usage is not None:
            expected_charge=usage_micro_usd(completed_usage,now=self._clock())
            inp=completed_usage['input_tokens'];out=completed_usage['output_tokens']
        # Burn before dispatch. A lost finish ACK is never repeated or refunded.
        self._reservation=None
        value=self._mutation('SELECT app_public_product_control.finish(:budget,CAST(:ticket AS uuid),CAST(:inp AS integer),CAST(:out AS integer))',
            dict(budget=self._ref,ticket=reservation.ticket,inp=inp,out=out))
        expected_status='uncertain' if completed_usage is None else 'settled'
        if (set(value)!={'status','ticket','charged'} or value.get('status')!=expected_status or value.get('ticket')!=reservation.ticket
                or type(value.get('charged')) is not int or not 0<value['charged']<=reservation.amount
                or value['charged']!=(reservation.amount if completed_usage is None else expected_charge)):
            self._operation._quarantine();raise RuntimeError('budget settlement outcome unconfirmed')
        if completed_usage is None:self._operation._quarantine()
        return value['charged']
