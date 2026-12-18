"""Courier services for delivery orders: Uber Direct and DoorDash Drive, each through the restaurant's own
account with that service (the restaurant is billed by the courier service directly).

Both are written against the providers' public API documentation and have not yet been run against
their sandboxes (credentials pending). Every response is mapped to our DeliveryStatus; webhooks are only
a hint, after which the delivery is re-read from the provider.
"""
import base64
import hashlib
import hmac
import json
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

import httpx
import jwt

from app.models.enums import DeliveryProviderCode, DeliveryStatus

TIMEOUT = httpx.Timeout(20.0)
# Tests install an httpx.MockTransport here; None = the real network.
transport: httpx.BaseTransport | None = None


def _client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, transport=transport)


class CourierError(Exception):
    def __init__(self, message: str, *, code: str = "courier_error", retryable: bool = False):
        super().__init__(message)
        self.message, self.code, self.retryable = message, code, retryable


@dataclass(frozen=True)
class Address:
    line1: str
    city: str
    province: str
    postal_code: str
    line2: str | None = None
    country: str = "CA"

    def one_line(self) -> str:
        street = ", ".join(x for x in (self.line1, self.line2) if x)
        return f"{street}, {self.city}, {self.province} {self.postal_code}, Canada"


@dataclass(frozen=True)
class CourierRequest:
    external_id: str
    pickup_name: str
    pickup_address: Address
    pickup_phone: str
    pickup_instructions: str | None
    dropoff_name: str
    dropoff_address: Address
    dropoff_phone: str
    dropoff_instructions: str | None
    items: list[tuple[str, int]]
    order_value_cents: int
    pickup_ready_at: datetime | None = None


@dataclass(frozen=True)
class CourierInfo:
    provider_ref: str
    status: DeliveryStatus
    provider_status: str
    fee_cents: int | None = None
    tracking_url: str | None = None
    courier_name: str | None = None
    courier_phone: str | None = None
    pickup_eta: datetime | None = None
    dropoff_eta: datetime | None = None
    extra: dict = field(default_factory=dict)


def _dt(v) -> datetime | None:  # noqa: ANN001
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def _raise_for(r: httpx.Response, who: str) -> None:
    if r.status_code < 400:
        return
    try:
        body = r.json()
    except ValueError:
        body = {}
    msg = body.get("message") or body.get("error") or body.get("field_errors") or f"HTTP {r.status_code}"
    code = body.get("code") or body.get("error_code") or f"http_{r.status_code}"
    raise CourierError(f"{who}: {msg}"[:300], code=str(code)[:60],
                       retryable=r.status_code in (408, 409, 425, 429) or r.status_code >= 500)


class CourierProvider(ABC):
    code: DeliveryProviderCode
    required: tuple[str, ...]

    @abstractmethod
    def create(self, req: CourierRequest) -> CourierInfo: ...

    @abstractmethod
    def get(self, provider_ref: str, external_id: str) -> CourierInfo: ...

    @abstractmethod
    def cancel(self, provider_ref: str, external_id: str) -> CourierInfo: ...

    @abstractmethod
    def check(self) -> None:
        """Prove the credentials work (an authenticated read). Raises CourierError."""

    @abstractmethod
    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> dict:
        """Check the webhook came from the provider; returns {"provider_ref"?, "external_id"?}."""


# ======================= Uber Direct =======================
UBER_STATUS = {
    "pending": DeliveryStatus.REQUESTED, "pickup": DeliveryStatus.ASSIGNED,
    "pickup_complete": DeliveryStatus.PICKED_UP, "dropoff": DeliveryStatus.PICKED_UP,
    "delivered": DeliveryStatus.DELIVERED, "canceled": DeliveryStatus.CANCELED, "returned": DeliveryStatus.FAILED,
}
_uber_tokens: dict[str, tuple[str, float]] = {}
_uber_lock = threading.Lock()


class UberDirect(CourierProvider):
    """Uber Direct (DaaS) API: OAuth client credentials, then /v1/customers/{customer_id}/deliveries."""
    code = DeliveryProviderCode.UBER_DIRECT
    required = ("customer_id", "client_id", "client_secret")
    auth_url = "https://auth.uber.com/oauth/v2/token"
    api = "https://api.uber.com/v1/customers"

    def __init__(self, creds: dict[str, str], *, sandbox: bool):
        self.customer_id, self.client_id, self.client_secret = (creds[k] for k in self.required)
        self.signing_key = creds.get("webhook_signing_key")
        self.sandbox = sandbox

    def _token(self) -> str:
        with _uber_lock:
            tok = _uber_tokens.get(self.client_id)
            if tok and tok[1] > time.time() + 60:
                return tok[0]
        with _client() as c:
            try:
                r = c.post(self.auth_url, data={"client_id": self.client_id, "client_secret": self.client_secret,
                                                "grant_type": "client_credentials", "scope": "eats.deliveries"})
            except httpx.HTTPError as e:
                raise CourierError("Uber is unreachable", code="courier_unavailable", retryable=True) from e
        _raise_for(r, "Uber sign-in")
        data = r.json()
        with _uber_lock:
            _uber_tokens[self.client_id] = (data["access_token"], time.time() + int(data.get("expires_in", 3600)))
        return data["access_token"]

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        with _client() as c:
            try:
                r = c.request(method, f"{self.api}/{self.customer_id}{path}", json=body,
                              headers={"Authorization": f"Bearer {self._token()}"})
            except httpx.HTTPError as e:
                raise CourierError("Uber is unreachable", code="courier_unavailable", retryable=True) from e
        if r.status_code == 401:
            _uber_tokens.pop(self.client_id, None)
        _raise_for(r, "Uber")
        return r.json() if r.content else {}

    @staticmethod
    def _addr(a: Address) -> str:
        return json.dumps({"street_address": [x for x in (a.line1, a.line2) if x], "city": a.city, "state": a.province,
                           "zip_code": a.postal_code, "country": a.country})

    @staticmethod
    def _info(d: dict) -> CourierInfo:
        courier = d.get("courier") or {}
        status = str(d.get("status") or "pending")
        mapped = UBER_STATUS.get(status, DeliveryStatus.REQUESTED)
        if mapped == DeliveryStatus.REQUESTED and courier.get("name"):
            mapped = DeliveryStatus.ASSIGNED
        return CourierInfo(provider_ref=d["id"], status=mapped, provider_status=status, fee_cents=d.get("fee"),
                           tracking_url=d.get("tracking_url"), courier_name=courier.get("name"),
                           courier_phone=courier.get("phone_number"), pickup_eta=_dt(d.get("pickup_eta")),
                           dropoff_eta=_dt(d.get("dropoff_eta")))

    def create(self, req: CourierRequest) -> CourierInfo:
        body = {
            "external_id": req.external_id,
            "pickup_name": req.pickup_name, "pickup_address": self._addr(req.pickup_address),
            "pickup_phone_number": req.pickup_phone, "pickup_notes": req.pickup_instructions or "",
            "dropoff_name": req.dropoff_name, "dropoff_address": self._addr(req.dropoff_address),
            "dropoff_phone_number": req.dropoff_phone, "dropoff_notes": req.dropoff_instructions or "",
            "manifest_items": [{"name": n[:100], "quantity": q, "size": "small"} for n, q in req.items],
            "manifest_total_value": req.order_value_cents,
        }
        if req.pickup_ready_at:
            body["pickup_ready_dt"] = req.pickup_ready_at.isoformat()
        if self.sandbox:  # Uber's simulated courier in test accounts
            body["test_specifications"] = {"robo_courier_specification": {"mode": "auto"}}
        return self._info(self._call("POST", "/deliveries", body))

    def get(self, provider_ref: str, external_id: str) -> CourierInfo:
        return self._info(self._call("GET", f"/deliveries/{provider_ref}"))

    def cancel(self, provider_ref: str, external_id: str) -> CourierInfo:
        return self._info(self._call("POST", f"/deliveries/{provider_ref}/cancel"))

    def check(self) -> None:
        self._call("GET", "/deliveries?limit=1")

    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> dict:
        if not self.signing_key:
            raise CourierError("No webhook signing key is saved for Uber", code="webhook_not_configured")
        sig = headers.get("x-uber-signature") or headers.get("x-postmates-signature") or ""
        expected = hmac.new(self.signing_key.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig.lower(), expected):
            raise CourierError("Invalid webhook signature", code="invalid_signature")
        data = json.loads(body or b"{}")
        d = data.get("data") or {}
        return {"provider_ref": data.get("delivery_id") or d.get("id"), "external_id": d.get("external_id")}


# ======================= DoorDash Drive =======================
DD_STATUS = {
    "quote": DeliveryStatus.REQUESTED, "created": DeliveryStatus.REQUESTED,
    "confirmed": DeliveryStatus.ASSIGNED, "enroute_to_pickup": DeliveryStatus.ASSIGNED,
    "arrived_at_pickup": DeliveryStatus.ASSIGNED, "picked_up": DeliveryStatus.PICKED_UP,
    "enroute_to_dropoff": DeliveryStatus.PICKED_UP, "arrived_at_dropoff": DeliveryStatus.PICKED_UP,
    "delivered": DeliveryStatus.DELIVERED, "cancelled": DeliveryStatus.CANCELED,
    "enroute_to_return": DeliveryStatus.FAILED, "returned": DeliveryStatus.FAILED,
}


class DoorDashDrive(CourierProvider):
    """DoorDash Drive API v2 with a DoorDash-signed JWT (DD-JWT-V1)."""
    code = DeliveryProviderCode.DOORDASH_DRIVE
    required = ("developer_id", "key_id", "signing_secret")
    api = "https://openapi.doordash.com/drive/v2"

    def __init__(self, creds: dict[str, str], *, sandbox: bool):
        self.developer_id, self.key_id, self.signing_secret = (creds[k] for k in self.required)
        self.webhook_token = creds.get("webhook_token")
        self.sandbox = sandbox  # sandbox vs production is decided by which DoorDash keys are used

    def _jwt(self) -> str:
        secret = self.signing_secret + "=" * (-len(self.signing_secret) % 4)
        try:
            key = base64.urlsafe_b64decode(secret)
        except ValueError as e:
            raise CourierError("The DoorDash signing secret is not valid", code="invalid_credentials") from e
        now = int(time.time())
        return jwt.encode({"aud": "doordash", "iss": self.developer_id, "kid": self.key_id, "exp": now + 300,
                           "iat": now}, key, algorithm="HS256", headers={"dd-ver": "DD-JWT-V1"})

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        with _client() as c:
            try:
                r = c.request(method, f"{self.api}{path}", json=body,
                              headers={"Authorization": f"Bearer {self._jwt()}"})
            except httpx.HTTPError as e:
                raise CourierError("DoorDash is unreachable", code="courier_unavailable", retryable=True) from e
        _raise_for(r, "DoorDash")
        return r.json() if r.content else {}

    @staticmethod
    def _info(d: dict) -> CourierInfo:
        status = str(d.get("delivery_status") or "created")
        return CourierInfo(
            provider_ref=d.get("external_delivery_id") or "", status=DD_STATUS.get(status, DeliveryStatus.REQUESTED),
            provider_status=status, fee_cents=d.get("fee"), tracking_url=d.get("tracking_url"),
            courier_name=d.get("dasher_name"),
            courier_phone=d.get("dasher_dropoff_phone_number") or d.get("dasher_phone_number"),
            pickup_eta=_dt(d.get("pickup_time_estimated")), dropoff_eta=_dt(d.get("dropoff_time_estimated")))

    def create(self, req: CourierRequest) -> CourierInfo:
        body = {
            "external_delivery_id": req.external_id,
            "pickup_address": req.pickup_address.one_line(), "pickup_business_name": req.pickup_name,
            "pickup_phone_number": req.pickup_phone, "pickup_instructions": req.pickup_instructions or "",
            "dropoff_address": req.dropoff_address.one_line(), "dropoff_contact_given_name": req.dropoff_name,
            "dropoff_phone_number": req.dropoff_phone, "dropoff_instructions": req.dropoff_instructions or "",
            "order_value": req.order_value_cents,
            "items": [{"name": n[:100], "quantity": q} for n, q in req.items],
        }
        if req.pickup_ready_at:
            body["pickup_time"] = req.pickup_ready_at.isoformat()
        return self._info(self._call("POST", "/deliveries", body))

    def get(self, provider_ref: str, external_id: str) -> CourierInfo:
        return self._info(self._call("GET", f"/deliveries/{external_id}"))

    def cancel(self, provider_ref: str, external_id: str) -> CourierInfo:
        return self._info(self._call("PUT", f"/deliveries/{external_id}/cancel"))

    def check(self) -> None:
        try:
            self._call("GET", "/deliveries/tablyx-credentials-check")
        except CourierError as e:
            if e.code in ("http_404", "not_found", "resource_not_found"):
                return  # authenticated; the made-up delivery simply does not exist
            raise

    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> dict:
        if not self.webhook_token:
            raise CourierError("No webhook token is saved for DoorDash", code="webhook_not_configured")
        got = headers.get("authorization") or ""
        if not hmac.compare_digest(got.removeprefix("Bearer ").strip(), self.webhook_token):
            raise CourierError("Invalid webhook token", code="invalid_signature")
        data = json.loads(body or b"{}")
        return {"external_id": data.get("external_delivery_id"), "provider_ref": data.get("external_delivery_id")}


PROVIDERS: dict[DeliveryProviderCode, type[CourierProvider]] = {
    DeliveryProviderCode.UBER_DIRECT: UberDirect, DeliveryProviderCode.DOORDASH_DRIVE: DoorDashDrive,
}


def make(code: DeliveryProviderCode, creds: dict[str, str], *, sandbox: bool) -> CourierProvider:
    cls = PROVIDERS.get(code)
    if cls is None:
        raise CourierError("Unknown courier service", code="invalid_provider")
    missing = [k for k in cls.required if not (creds.get(k) or "").strip()]
    if missing:
        raise CourierError(f"Missing: {', '.join(missing)}", code="credentials_incomplete")
    return cls(creds, sandbox=sandbox)
