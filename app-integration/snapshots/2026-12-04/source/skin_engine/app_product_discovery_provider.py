"""Existing pinned key, bounded HTTPS and cumulative budget; no new credentials."""
from .app_public_product_provider import PublicProductProvider, ProductMemberChanged, ProductProviderFailure
from .app_public_product_budget import PublicProductBudget
from .product_discovery_protocol import discovery_request, completed_discovery_response, resolved_products
from .product_discovery_catalog import ProductDiscoveryError
import logging


class PublicProductDiscoveryProvider(PublicProductProvider):
    def discover(self, *, query=None, image=None, label_target=None, budget, reservation, authority):
        if self._used:
            raise PermissionError('discovery cannot replay')
        self._used = True
        p = self._check()
        if (type(budget) is not PublicProductBudget or budget._operation is not self._operation
                or budget._ref != p['binding']['budget_ref'] or not callable(authority)
                or reservation.attempt_units != (2 if image is not None else 1)):
            raise TypeError('original budget and text/image attempt units required')
        if label_target is not None:
            from .product_label_lookup import label_request
            body = label_request(label_target)
        else:
            body = discovery_request(query=query, image=image)
        budget.require_pending_reservation(reservation)
        try:
            authority()
        except ProductMemberChanged:
            budget.cancel_before_dispatch(reservation)
            self._confirmed_member_outcome = 'cancelled'
            raise
        key = self._key()
        try:
            authority()
        except ProductMemberChanged:
            budget.cancel_before_dispatch(reservation)
            self._confirmed_member_outcome = 'cancelled'
            raise
        self._check()
        budget.begin_provider_dispatch(reservation)
        raw = self._send(body, key)
        try:
            payload, usage = completed_discovery_response(raw, now=self._clock(), allow_output_limit=label_target is not None)
        except Exception:
            self._operation._quarantine()
            raise ProductProviderFailure('result_validation_unconfirmed', 200) from None
        budget.finish(reservation, completed_usage=usage)
        self._confirmed_member_outcome = 'failed'
        authority()
        self._check()
        try:
            if label_target is not None:
                from .product_label_lookup import read_label
                return read_label(payload, label_target) if payload.get("status") == "completed" else None
            products = resolved_products(payload)
            if not products:
                logging.getLogger(__name__).error("PRODUCT_DISCOVERY_DIAGNOSTIC empty_model_resolution")
            return products
        except (ProductDiscoveryError, ValueError, TypeError, KeyError) as error:
            allowed = {"unexpected discovery output", "one completed search and answer required", "product identity unavailable", "bounded structured products required", "invalid product fields", "invalid catalog lookup clue", "invalid product text", "product-only text required"}
            reason = str(error) if str(error) in allowed else type(error).__name__
            logging.getLogger(__name__).error("PRODUCT_DISCOVERY_DIAGNOSTIC rejected_structure reason=%s", reason)
            # Completion and usage are known; invalid facts never enter catalog.
            return None if label_target is not None else []
