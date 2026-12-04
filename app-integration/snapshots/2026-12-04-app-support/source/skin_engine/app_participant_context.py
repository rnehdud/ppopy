"""Opaque participant context for future disabled account/quota composition.

The existing protection runtime authenticates a bearer token and resolves its
participant UUID server-side.  HTTP JSON must never be passed directly into
the account or freemium services.  A trusted adapter wraps the resolved UUID
in this non-serializable context after authentication succeeds.

This module does not authenticate a bearer token, expose an HTTP route, or
activate any runtime.  The issuer is an internal composition seam for the
future adapter that already owns bearer verification.
"""

from __future__ import annotations

from uuid import UUID


_ISSUER = object()


def _canonical_participant_id(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("participant_id must be a canonical UUID")
    try:
        canonical = str(UUID(value))
    except (ValueError, AttributeError) as exc:
        raise ValueError("participant_id must be a canonical UUID") from exc
    if value != canonical:
        raise ValueError("participant_id must be a canonical UUID")
    return canonical


class ServerParticipantContext:
    """Non-JSON context created only after server bearer authentication."""

    __slots__ = ("_participant_id",)

    def __init__(self, participant_id: str, *, _issuer: object = None):
        if _issuer is not _ISSUER:
            raise TypeError("server participant context must be issued by the session verifier")
        object.__setattr__(self, "_participant_id", _canonical_participant_id(participant_id))

    @property
    def participant_id(self) -> str:
        return self._participant_id

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("server participant context is immutable")


def issue_server_participant_context(participant_id: str) -> ServerParticipantContext:
    """Wrap the UUID returned by the trusted bearer-session verifier.

    This function belongs at the server adapter seam after token digest lookup;
    it must never be called with a participant id from an HTTP request body.
    """
    return ServerParticipantContext(participant_id, _issuer=_ISSUER)


def require_server_participant_context(value: object) -> ServerParticipantContext:
    if type(value) is not ServerParticipantContext:
        raise ValueError("server-authenticated participant context required")
    return value
