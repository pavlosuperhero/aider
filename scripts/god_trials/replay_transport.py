"""Research-only fixed-packet replay transport for controlled timing studies.

Strictly isolated under ``scripts/god_trials/`` (never imported by ``aider/grace.py``).
Ensures that Track D timing comparisons between ``EARLY`` and ``EVENT`` delivery
modes receive byte-identical UTF-8 packet bytes, identical SHA-256 digests,
identical message roles, and identical packet delimiters.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Literal

DeliveryMode = Literal["EARLY", "EVENT"]

DEFAULT_OPEN_DELIMITER = "<<<GRACE_MEMORY_PACKET_BEGIN>>>"
DEFAULT_CLOSE_DELIMITER = "<<<GRACE_MEMORY_PACKET_END>>>"
DEFAULT_MESSAGE_ROLE = "user"


@dataclass(frozen=True)
class ReplayPacket:
    """Immutable serialized packet emitted by FixedPacketReplayTransport."""

    mode: DeliveryMode
    role: str
    open_delimiter: str
    close_delimiter: str
    payload_bytes: bytes
    sha256: str
    record_ids: tuple[str, ...]

    @property
    def payload_text(self) -> str:
        return self.payload_bytes.decode("utf-8")


@dataclass(frozen=True)
class ParityCheckResult:
    """Result of verifying byte-level parity between EARLY and EVENT packets."""

    identical: bool
    early_sha256: str
    event_sha256: str
    early_byte_length: int
    event_byte_length: int
    reason: str = ""


class FixedPacketReplayTransport:
    """Delivers byte-identical pre-rendered memory packets across EARLY and EVENT modes.

    The exact UTF-8 byte sequence (including delimiters and newlines) is frozen
    at construction time so that timing experiments cannot be confounded by
    formatting, truncation, role, or wrapper drift between EARLY and EVENT arms.
    """

    def __init__(
        self,
        body_text: str,
        *,
        record_ids: tuple[str, ...] = (),
        role: str = DEFAULT_MESSAGE_ROLE,
        open_delimiter: str = DEFAULT_OPEN_DELIMITER,
        close_delimiter: str = DEFAULT_CLOSE_DELIMITER,
    ) -> None:
        if not role:
            raise ValueError("role must be a non-empty string")
        if not open_delimiter or not close_delimiter:
            raise ValueError("open_delimiter and close_delimiter must be non-empty")

        self._role = role
        self._open_delimiter = open_delimiter
        self._close_delimiter = close_delimiter
        self._record_ids = tuple(record_ids)

        normalized_body = body_text.replace("\r\n", "\n")
        framed = f"{open_delimiter}\n{normalized_body}\n{close_delimiter}\n"
        self._payload_bytes = framed.encode("utf-8")
        self._sha256 = hashlib.sha256(self._payload_bytes).hexdigest()

    @property
    def role(self) -> str:
        return self._role

    @property
    def open_delimiter(self) -> str:
        return self._open_delimiter

    @property
    def close_delimiter(self) -> str:
        return self._close_delimiter

    @property
    def payload_bytes(self) -> bytes:
        return self._payload_bytes

    @property
    def sha256(self) -> str:
        return self._sha256

    @property
    def record_ids(self) -> tuple[str, ...]:
        return self._record_ids

    def deliver(self, mode: DeliveryMode) -> ReplayPacket:
        """Emit the frozen packet for the requested timing mode ('EARLY' or 'EVENT')."""
        if mode not in ("EARLY", "EVENT"):
            raise ValueError(f"Unsupported replay mode: {mode!r}; expected 'EARLY' or 'EVENT'")
        return ReplayPacket(
            mode=mode,
            role=self._role,
            open_delimiter=self._open_delimiter,
            close_delimiter=self._close_delimiter,
            payload_bytes=self._payload_bytes,
            sha256=self._sha256,
            record_ids=self._record_ids,
        )

    def as_chat_message(self, mode: DeliveryMode) -> dict[str, str]:
        """Return a role/content chat message dictionary for the requested mode."""
        packet = self.deliver(mode)
        return {
            "role": packet.role,
            "content": packet.payload_text,
        }


def verify_early_event_parity(
    early_bytes: bytes | ReplayPacket,
    event_bytes: bytes | ReplayPacket,
) -> ParityCheckResult:
    """Verify exact byte-level (and metadata, if ReplayPacket) parity between EARLY and EVENT."""
    if isinstance(early_bytes, ReplayPacket) and isinstance(event_bytes, ReplayPacket):
        if early_bytes.role != event_bytes.role:
            return ParityCheckResult(
                identical=False,
                early_sha256=early_bytes.sha256,
                event_sha256=event_bytes.sha256,
                early_byte_length=len(early_bytes.payload_bytes),
                event_byte_length=len(event_bytes.payload_bytes),
                reason=f"Role mismatch: {early_bytes.role!r} != {event_bytes.role!r}",
            )
        if (
            early_bytes.open_delimiter != event_bytes.open_delimiter
            or early_bytes.close_delimiter != event_bytes.close_delimiter
        ):
            return ParityCheckResult(
                identical=False,
                early_sha256=early_bytes.sha256,
                event_sha256=event_bytes.sha256,
                early_byte_length=len(early_bytes.payload_bytes),
                event_byte_length=len(event_bytes.payload_bytes),
                reason="Delimiter mismatch between EARLY and EVENT packets",
            )
        raw_early = early_bytes.payload_bytes
        raw_event = event_bytes.payload_bytes
    else:
        raw_early = (
            early_bytes.payload_bytes if isinstance(early_bytes, ReplayPacket) else bytes(early_bytes)
        )
        raw_event = (
            event_bytes.payload_bytes if isinstance(event_bytes, ReplayPacket) else bytes(event_bytes)
        )

    early_sha = hashlib.sha256(raw_early).hexdigest()
    event_sha = hashlib.sha256(raw_event).hexdigest()
    identical = raw_early == raw_event and early_sha == event_sha
    reason = "" if identical else "UTF-8 payload bytes differ between EARLY and EVENT"
    return ParityCheckResult(
        identical=identical,
        early_sha256=early_sha,
        event_sha256=event_sha,
        early_byte_length=len(raw_early),
        event_byte_length=len(raw_event),
        reason=reason,
    )
