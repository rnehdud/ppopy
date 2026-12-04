"""NICEPAY REST v1 Server-approval payment boundary for P3-A04.

The module deliberately keeps credentials outside serializable payment state.  It
implements the canonical KRW 9,900 order, callback verification, idempotent
approval/webhook handling, cancellation, and timeout reconciliation.  The
in-memory repository is for deterministic contract tests; PostgreSQL is the
production source of truth defined by migration 0002.
"""

from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass, replace
from enum import Enum
import hashlib
import hmac
import json
from threading import RLock
from typing import Any, Callable, Mapping, Protocol
from urllib import error, request
from uuid import uuid4


NICEPAY_API_BASE = "https://api.nicepay.co.kr"
NICEPAY_SANDBOX_API_BASE = "https://sandbox-api.nicepay.co.kr"
INITIAL_PRODUCT_CODE = "personalized-care-once"
INITIAL_PRODUCT_NAME = "개인화 1회권"
INITIAL_AMOUNT_KRW = 9_900


def api_base_for_environment(environment: str) -> str:
    """Return the fail-closed NICEPAY REST host for the explicit runtime environment."""

    if environment == "test":
        return NICEPAY_SANDBOX_API_BASE
    if environment == "production":
        return NICEPAY_API_BASE
    raise ValueError("NICEPAY environment must be test or production")


def validate_client_key_for_environment(client_key: str, environment: str) -> None:
    """Reject TEST/production key-family mixing before opening a payment window."""

    if environment == "test" and client_key.startswith("S2_"):
        return
    if environment == "production" and client_key.startswith(("R1_", "R2_")):
        return
    raise ValueError("NICEPAY client key does not match the runtime environment")


class PaymentState(str, Enum):
    CREATED = "CREATED"
    AUTH_PENDING = "AUTH_PENDING"
    APPROVAL_PENDING = "APPROVAL_PENDING"
    PAID = "PAID"
    FAILED = "FAILED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELLED = "CANCELLED"
    REFUND_PENDING = "REFUND_PENDING"
    REFUNDED = "REFUNDED"


@dataclass(frozen=True)
class NicepayCredentials:
    client_key: str
    secret_key: str

    def __post_init__(self) -> None:
        if not self.client_key or not self.secret_key:
            raise ValueError("NICEPAY runtime credentials are required")

    def __repr__(self) -> str:
        return "NicepayCredentials(client_key=<redacted>, secret_key=<redacted>)"


@dataclass(frozen=True)
class Order:
    order_id: str
    participant_id: str
    product_code: str
    goods_name: str
    amount_krw: int
    state: PaymentState = PaymentState.CREATED
    tid: str | None = None
    entitlement_granted: bool = False


class PaymentBoundaryError(ValueError):
    """Safe public error that never embeds provider payloads or credentials."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class AmbiguousProviderResult(RuntimeError):
    """The provider may have processed the request; inquiry is required."""


class Transport(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> Mapping[str, Any]: ...


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def callback_signature(auth_token: str, client_key: str, amount: int, secret_key: str) -> str:
    return _sha256_text(f"{auth_token}{client_key}{amount}{secret_key}")


def transaction_signature(tid: str, amount: int, edi_date: str, secret_key: str) -> str:
    return _sha256_text(f"{tid}{amount}{edi_date}{secret_key}")


def _matches_signature(expected: str, supplied: Any) -> bool:
    return isinstance(supplied, str) and hmac.compare_digest(expected, supplied.lower())


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
) -> Mapping[str, Any]:
    req = request.Request(url, data=body, method=method, headers=dict(headers))
    try:
        with request.urlopen(req, timeout=10) as response:
            decoded = json.loads(response.read().decode("utf-8"))
    except (TimeoutError, error.URLError) as exc:
        raise AmbiguousProviderResult("NICEPAY result requires transaction inquiry") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AmbiguousProviderResult("NICEPAY returned an unreadable response") from exc
    if not isinstance(decoded, Mapping):
        raise AmbiguousProviderResult("NICEPAY returned an invalid response")
    return decoded


class NicepayClient:
    """Minimal REST v1 client. Authorization is created only at call time."""

    def __init__(
        self,
        credentials: NicepayCredentials,
        *,
        transport: Transport = _urllib_transport,
        api_base: str = NICEPAY_API_BASE,
    ) -> None:
        self._credentials = credentials
        self._transport = transport
        self._api_base = api_base.rstrip("/")

    @property
    def client_key(self) -> str:
        # The client key is public by design and is used by NICEPAY JS SDK.
        return self._credentials.client_key

    def _headers(self) -> dict[str, str]:
        raw = f"{self._credentials.client_key}:{self._credentials.secret_key}".encode("utf-8")
        return {
            "Authorization": "Basic " + b64encode(raw).decode("ascii"),
            "Content-Type": "application/json;charset=utf-8",
            "Accept": "application/json",
        }

    def _call(self, method: str, path: str, payload: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
        body = None
        if payload is not None:
            body = json.dumps(dict(payload), separators=(",", ":")).encode("utf-8")
        try:
            return self._transport(method, self._api_base + path, self._headers(), body)
        except AmbiguousProviderResult:
            raise
        except Exception as exc:
            raise AmbiguousProviderResult("NICEPAY result requires transaction inquiry") from exc

    def approve(self, tid: str, amount: int) -> Mapping[str, Any]:
        return self._call("POST", f"/v1/payments/{tid}", {"amount": amount})

    def inquire(self, tid: str) -> Mapping[str, Any]:
        return self._call("GET", f"/v1/payments/{tid}")

    def cancel(self, tid: str, amount: int, reason: str) -> Mapping[str, Any]:
        return self._call(
            "POST",
            f"/v1/payments/{tid}/cancel",
            # Omitting cancelAmt requests a full cancellation. ``amount`` stays
            # in the method contract so callers must retain server authority,
            # but it is not an official cancellation request field.
            {"reason": reason[:100], "orderId": str(uuid4())},
        )

    def verify_callback(self, payload: Mapping[str, Any]) -> bool:
        try:
            amount = int(payload["amount"])
            expected = callback_signature(
                str(payload["authToken"]),
                self._credentials.client_key,
                amount,
                self._credentials.secret_key,
            )
        except (KeyError, TypeError, ValueError):
            return False
        return _matches_signature(expected, payload.get("signature"))

    def verify_transaction(self, payload: Mapping[str, Any]) -> bool:
        try:
            amount = int(payload["amount"])
            expected = transaction_signature(
                str(payload["tid"]), amount, str(payload["ediDate"]), self._credentials.secret_key
            )
        except (KeyError, TypeError, ValueError):
            return False
        return _matches_signature(expected, payload.get("signature"))


class InMemoryPaymentRepository:
    """Atomic test repository mirroring the constraints in SQL migration 0002."""

    def __init__(self) -> None:
        self.lock = RLock()
        self.orders: dict[str, Order] = {}
        self.event_fingerprints: set[str] = set()

    def insert(self, order: Order) -> None:
        with self.lock:
            if order.order_id in self.orders:
                raise PaymentBoundaryError("duplicate_order", "주문이 이미 존재합니다.", 409)
            self.orders[order.order_id] = order

    def get(self, order_id: str) -> Order:
        try:
            return self.orders[order_id]
        except KeyError as exc:
            raise PaymentBoundaryError("order_not_found", "주문을 확인할 수 없습니다.", 404) from exc

    def put(self, order: Order) -> Order:
        self.orders[order.order_id] = order
        return order


class PaymentCoordinator:
    """Canonical order/payment state machine with provider-call idempotency."""

    def __init__(self, client: NicepayClient, repository: InMemoryPaymentRepository | None = None) -> None:
        self.client = client
        self.repository = repository or InMemoryPaymentRepository()

    def create_order(self, participant_id: str, *, product_code: str = INITIAL_PRODUCT_CODE) -> Order:
        if not participant_id:
            raise PaymentBoundaryError("session_required", "보호 세션이 필요합니다.", 401)
        if product_code != INITIAL_PRODUCT_CODE:
            raise PaymentBoundaryError("unsupported_product", "결제 가능한 상품이 아닙니다.")
        order = Order(
            order_id=str(uuid4()),
            participant_id=participant_id,
            product_code=product_code,
            goods_name=INITIAL_PRODUCT_NAME,
            amount_krw=INITIAL_AMOUNT_KRW,
        )
        self.repository.insert(order)
        return order

    def payment_window_request(self, order_id: str, participant_id: str, return_url: str) -> dict[str, Any]:
        if not return_url.startswith("https://"):
            raise PaymentBoundaryError("https_required", "결제 반환 주소는 HTTPS여야 합니다.")
        with self.repository.lock:
            order = self._owned_order(order_id, participant_id)
            if order.state not in {PaymentState.CREATED, PaymentState.AUTH_PENDING}:
                raise PaymentBoundaryError("invalid_order_state", "현재 주문 상태에서 결제를 시작할 수 없습니다.", 409)
            order = self.repository.put(replace(order, state=PaymentState.AUTH_PENDING))
            return {
                "clientId": self.client.client_key,
                "method": "card",
                "orderId": order.order_id,
                "amount": order.amount_krw,
                "goodsName": order.goods_name,
                "returnUrl": return_url,
            }

    def approve_callback(self, payload: Mapping[str, Any], participant_id: str) -> Order:
        if payload.get("authResultCode") != "0000":
            order_id = str(payload.get("orderId", ""))
            with self.repository.lock:
                order = self._owned_order(order_id, participant_id)
                return self.repository.put(replace(order, state=PaymentState.FAILED))

        order_id = str(payload.get("orderId", ""))
        try:
            amount = int(payload.get("amount"))
        except (TypeError, ValueError) as exc:
            raise PaymentBoundaryError("invalid_amount", "결제 금액을 확인할 수 없습니다.") from exc
        tid = str(payload.get("tid", ""))
        if not tid or not self.client.verify_callback(payload):
            raise PaymentBoundaryError("invalid_callback", "결제 인증 결과를 검증할 수 없습니다.")

        with self.repository.lock:
            order = self._owned_order(order_id, participant_id)
            self._validate_payable(order, amount)
            if order.state == PaymentState.PAID:
                if order.tid != tid:
                    raise PaymentBoundaryError("transaction_mismatch", "주문 거래번호가 일치하지 않습니다.", 409)
                return order
            if order.state == PaymentState.APPROVAL_PENDING:
                if order.tid != tid:
                    raise PaymentBoundaryError("transaction_mismatch", "주문 거래번호가 일치하지 않습니다.", 409)
                return order
            order = self.repository.put(
                replace(order, state=PaymentState.APPROVAL_PENDING, tid=tid)
            )

        try:
            response = self.client.approve(tid, order.amount_krw)
        except AmbiguousProviderResult:
            return self.repository.get(order_id)
        return self._apply_provider_result(order_id, response)

    def reconcile(self, order_id: str, participant_id: str) -> Order:
        with self.repository.lock:
            order = self._owned_order(order_id, participant_id)
            if order.tid is None:
                raise PaymentBoundaryError("transaction_missing", "조회할 결제 거래가 없습니다.", 409)
            tid = order.tid
        response = self.client.inquire(tid)
        return self._apply_provider_result(order_id, response)

    def cancel(self, order_id: str, participant_id: str, *, reason: str) -> Order:
        with self.repository.lock:
            order = self._owned_order(order_id, participant_id)
            if order.state in {PaymentState.CANCELLED, PaymentState.REFUNDED}:
                return order
            if order.state in {PaymentState.CREATED, PaymentState.AUTH_PENDING, PaymentState.FAILED}:
                return self.repository.put(
                    replace(order, state=PaymentState.CANCELLED, entitlement_granted=False)
                )
            if order.state not in {PaymentState.PAID, PaymentState.REFUND_PENDING} or not order.tid:
                raise PaymentBoundaryError("invalid_cancel_state", "현재 결제 상태에서 취소할 수 없습니다.", 409)
            order = self.repository.put(replace(order, state=PaymentState.REFUND_PENDING))

        try:
            response = self.client.cancel(order.tid, order.amount_krw, reason)
        except AmbiguousProviderResult:
            return self.repository.get(order_id)
        return self._apply_provider_result(order_id, response)

    def handle_webhook(self, payload: Mapping[str, Any]) -> tuple[str, Order]:
        if not self.client.verify_transaction(payload):
            raise PaymentBoundaryError("invalid_webhook", "결제 통보를 검증할 수 없습니다.")
        if payload.get("resultCode") != "0000" and payload.get("status") == "paid":
            raise PaymentBoundaryError("invalid_webhook_result", "성공하지 않은 결제 통보입니다.")
        order_id = str(payload.get("orderId", ""))
        fingerprint_fields = {
            key: payload.get(key)
            for key in ("tid", "cancelledTid", "orderId", "amount", "ediDate", "status")
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        with self.repository.lock:
            order = self.repository.get(order_id)
            self._validate_transaction_identity(order, payload)
            if fingerprint in self.repository.event_fingerprints:
                return "OK", order
            order = self._apply_status(order, str(payload.get("status", "")))
            self.repository.put(order)
            self.repository.event_fingerprints.add(fingerprint)
            return "OK", order

    def _owned_order(self, order_id: str, participant_id: str) -> Order:
        order = self.repository.get(order_id)
        if not hmac.compare_digest(order.participant_id, participant_id):
            raise PaymentBoundaryError("order_forbidden", "주문 접근 권한이 없습니다.", 403)
        return order

    @staticmethod
    def _validate_payable(order: Order, amount: int) -> None:
        if order.amount_krw != INITIAL_AMOUNT_KRW or amount != order.amount_krw:
            raise PaymentBoundaryError("amount_mismatch", "서버 주문 금액과 결제 금액이 일치하지 않습니다.")
        if order.state in {
            PaymentState.CANCEL_PENDING,
            PaymentState.CANCELLED,
            PaymentState.REFUND_PENDING,
            PaymentState.REFUNDED,
        }:
            raise PaymentBoundaryError("order_not_payable", "취소된 주문은 결제할 수 없습니다.", 409)

    @staticmethod
    def _validate_transaction_identity(order: Order, payload: Mapping[str, Any]) -> None:
        try:
            amount = int(payload["amount"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PaymentBoundaryError("invalid_amount", "결제 금액을 확인할 수 없습니다.") from exc
        if amount != order.amount_krw:
            raise PaymentBoundaryError("amount_mismatch", "서버 주문 금액과 결제 금액이 일치하지 않습니다.")
        if str(payload.get("orderId", "")) != order.order_id:
            raise PaymentBoundaryError("order_mismatch", "결제사 주문번호가 일치하지 않습니다.", 409)
        if order.tid and str(payload.get("tid")) != order.tid:
            raise PaymentBoundaryError("transaction_mismatch", "주문 거래번호가 일치하지 않습니다.", 409)

    def _apply_provider_result(self, order_id: str, payload: Mapping[str, Any]) -> Order:
        if not self.client.verify_transaction(payload):
            raise PaymentBoundaryError("invalid_provider_result", "결제사 응답을 검증할 수 없습니다.", 502)
        if payload.get("resultCode") != "0000" and payload.get("status") == "paid":
            raise PaymentBoundaryError("invalid_provider_result", "결제사 성공 응답을 확인할 수 없습니다.", 502)
        with self.repository.lock:
            order = self.repository.get(order_id)
            self._validate_transaction_identity(order, payload)
            order = self._apply_status(order, str(payload.get("status", "")))
            return self.repository.put(order)

    @staticmethod
    def _apply_status(order: Order, provider_status: str) -> Order:
        if provider_status == "paid":
            return replace(order, state=PaymentState.PAID, entitlement_granted=True)
        if provider_status in {"failed", "expired"}:
            if order.state == PaymentState.PAID:
                raise PaymentBoundaryError("illegal_state_regression", "완료된 결제를 실패로 되돌릴 수 없습니다.", 409)
            return replace(order, state=PaymentState.FAILED, entitlement_granted=False)
        if provider_status == "cancelled":
            terminal = PaymentState.REFUNDED if order.tid else PaymentState.CANCELLED
            return replace(order, state=terminal, entitlement_granted=False)
        if provider_status == "partialCancelled":
            return replace(order, state=PaymentState.REFUND_PENDING, entitlement_granted=False)
        if provider_status == "ready":
            return replace(order, state=PaymentState.APPROVAL_PENDING)
        raise PaymentBoundaryError("unknown_provider_state", "알 수 없는 결제 상태입니다.", 502)
