"""Bounded, synchronous, in-memory delivery router for personal nap/wake estimates.

Pure Python stdlib module with no transports, I/O, network calls, or external
dependencies. Dispatches across an ordered list of enabled channels per
recipient using a caller-supplied callback returning ``"accepted"``,
``"rejected"``, or ``"uncertain"``.

An acceptance records the provider response. Receipt remains unconfirmed.
Keep names, destinations, arbitrary text and media out of the event.

Contract and tradeoffs
- **Single-threaded use**. ``DeliveryRouter`` is strictly single-threaded and
  synchronous. Serialize access externally if shared.
- **Immutable IDs and creation timestamps**. callers must assign each logical
  estimate an immutable, unique ``event_id`` and an immutable ``created_mono``.
- **Retention and capacity**. valid event IDs (including those suppressed by
  opt-out, quiet, empty channels, or cooldown) are consumed per recipient before
  policy checks and retained until ``created_mono + max_ttl_s``, independent of
  each event's shorter freshness ``ttl_s``. This prevents replay after policy
  changes or extended-TTL replays, at the cost of holding dedup slots for up to
  ``max_ttl_s`` and failing closed (``"capacity_full"``) when a recipient hits
  ``max_seen_per_recipient`` active entries.

"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, TypeGuard

Channel = Literal["companion", "messages", "web"]
EventKind = Literal["nap", "wake"]
Outcome = Literal["accepted", "rejected", "uncertain"]
DecisionStatus = Literal["accepted", "rejected", "uncertain", "suppressed", "failed"]

CHANNELS: tuple[Channel, ...] = ("companion", "messages", "web")
EVENT_KINDS: tuple[EventKind, ...] = ("nap", "wake")
OUTCOMES: tuple[Outcome, ...] = ("accepted", "rejected", "uncertain")

_CHANNEL_SET = frozenset(CHANNELS)
_KIND_SET = frozenset(EVENT_KINDS)
_OUTCOME_SET = frozenset(OUTCOMES)

_MAX_RECIPIENT_ID_LEN = 64
_MAX_EVENT_ID_LEN = 128
_MAX_RECIPIENTS_LIMIT = 256
_MAX_SEEN_LIMIT = 10_000
_MAX_SECONDS_LIMIT = 86_400.0
_MINUTES_PER_DAY = 1440


def _is_finite_number(value: object) -> TypeGuard[int | float]:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _is_strict_int(value: object) -> TypeGuard[int]:
    return type(value) is int


def _is_clean_text(value: object, *, max_len: int) -> TypeGuard[str]:
    if type(value) is not str:
        return False
    if not value or len(value) > max_len:
        return False
    if value != value.strip():
        return False
    return all(ord(ch) >= 32 and ord(ch) != 127 for ch in value)


@dataclass(frozen=True, slots=True)
class EstimateEvent:
    """Personal nap or wake estimate to route synchronously."""

    event_id: str
    kind: EventKind
    created_mono: float
    ttl_s: float | None = None


@dataclass(frozen=True, slots=True)
class RecipientPolicy:
    """Per-recipient channel order, opt-out, quiet, and cooldown settings."""

    recipient_id: str
    channels: tuple[Channel, ...] = ()
    opted_out: bool = False
    quiet: bool = False
    quiet_until_mono: float | None = None
    quiet_minutes: tuple[int, int] | None = None
    cooldown_s: float | None = None


@dataclass(frozen=True, slots=True)
class DeliveryRequest:
    """Single channel dispatch attempt passed to the delivery callback."""

    event: EstimateEvent
    recipient_id: str
    channel: Channel
    attempt: int


@dataclass(frozen=True, slots=True)
class DeliveryAttempt:
    """Recorded outcome of one channel attempt."""

    channel: Channel
    outcome: Outcome
    reason: str


@dataclass(frozen=True, slots=True)
class RecipientDecision:
    """Routing outcome for a single recipient."""

    recipient_id: str
    status: DecisionStatus
    reason: str
    accepted_channel: Channel | None = None
    attempts: tuple[DeliveryAttempt, ...] = ()


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """Aggregate result of one synchronous dispatch call."""

    event_id: str | None
    status: Literal["ok", "failed"]
    reason: str
    decisions: tuple[RecipientDecision, ...] = ()


DeliveryCallback = Callable[[DeliveryRequest], str]


def _validate_policy(policy: object) -> RecipientPolicy:
    if type(policy) is not RecipientPolicy:
        raise TypeError("policy must be a RecipientPolicy")
    if not _is_clean_text(policy.recipient_id, max_len=_MAX_RECIPIENT_ID_LEN):
        raise ValueError("invalid recipient_id")
    if type(policy.channels) is not tuple:
        raise TypeError("channels must be a tuple of valid channel labels")
    if len(policy.channels) > len(CHANNELS):
        raise ValueError("too many channels")
    seen_channels: set[str] = set()
    for ch in policy.channels:
        if type(ch) is not str or ch not in _CHANNEL_SET:
            raise ValueError(f"invalid channel: {ch!r}")
        if ch in seen_channels:
            raise ValueError(f"duplicate channel: {ch!r}")
        seen_channels.add(ch)
    if type(policy.opted_out) is not bool:
        raise TypeError("opted_out must be bool")
    if type(policy.quiet) is not bool:
        raise TypeError("quiet must be bool")
    if policy.quiet_until_mono is not None and (
        not _is_finite_number(policy.quiet_until_mono) or policy.quiet_until_mono < 0.0
    ):
        raise ValueError("quiet_until_mono must be a finite non-negative number")
    if policy.quiet_minutes is not None:
        if type(policy.quiet_minutes) is not tuple or len(policy.quiet_minutes) != 2:
            raise ValueError("quiet_minutes must be a (start, end) tuple")
        start, end = policy.quiet_minutes
        if (
            not _is_strict_int(start)
            or not _is_strict_int(end)
            or not (0 <= start < _MINUTES_PER_DAY)
            or not (0 <= end < _MINUTES_PER_DAY)
            or start == end
        ):
            raise ValueError("quiet_minutes bounds must be distinct ints in [0, 1439]")
    if policy.cooldown_s is not None and (
        not _is_finite_number(policy.cooldown_s)
        or not (0.0 <= policy.cooldown_s <= _MAX_SECONDS_LIMIT)
    ):
        raise ValueError("cooldown_s must be finite in [0, 86400]")
    return policy


@dataclass(slots=True)
class _RecipientState:
    policy: RecipientPolicy
    seen: dict[str, float] = field(default_factory=dict)
    expiries: list[tuple[float, str]] = field(default_factory=list)
    cooldown_until: float = -1.0
    overflow_through: float = -1.0

    def prune(self, now_mono: float) -> int:
        removed = 0
        while self.expiries and self.expiries[0][0] <= now_mono:
            expires_mono, event_id = heapq.heappop(self.expiries)
            if self.seen.get(event_id) == expires_mono:
                del self.seen[event_id]
                removed += 1
        return removed

    def record_seen(self, event_id: str, expires_mono: float) -> None:
        self.seen[event_id] = expires_mono
        heapq.heappush(self.expiries, (expires_mono, event_id))


class DeliveryRouter:
    """Bounded, synchronous, fail-closed router for nap/wake estimate alerts."""

    def __init__(
        self,
        recipients: Sequence[RecipientPolicy],
        *,
        sender: DeliveryCallback | None = None,
        default_ttl_s: float = 300.0,
        max_ttl_s: float = 3600.0,
        default_cooldown_s: float = 60.0,
        max_recipients: int = 16,
        max_seen_per_recipient: int = 256,
    ) -> None:
        if not _is_strict_int(max_recipients) or not (
            1 <= max_recipients <= _MAX_RECIPIENTS_LIMIT
        ):
            raise ValueError("max_recipients must be an int in [1, 256]")
        if not _is_strict_int(max_seen_per_recipient) or not (
            1 <= max_seen_per_recipient <= _MAX_SEEN_LIMIT
        ):
            raise ValueError("max_seen_per_recipient must be an int in [1, 10000]")
        if not _is_finite_number(max_ttl_s) or not (
            0.0 < max_ttl_s <= _MAX_SECONDS_LIMIT
        ):
            raise ValueError("max_ttl_s must be finite in (0, 86400]")
        if not _is_finite_number(default_ttl_s) or not (
            0.0 < default_ttl_s <= max_ttl_s
        ):
            raise ValueError("default_ttl_s must be finite in (0, max_ttl_s]")
        if not _is_finite_number(default_cooldown_s) or not (
            0.0 <= default_cooldown_s <= _MAX_SECONDS_LIMIT
        ):
            raise ValueError("default_cooldown_s must be finite in [0, 86400]")
        if sender is not None and not callable(sender):
            raise TypeError("sender must be callable or None")
        if isinstance(recipients, (str, bytes)):
            raise TypeError("recipients must be a sequence of RecipientPolicy")

        states: dict[str, _RecipientState] = {}
        try:
            iterator = iter(recipients)
        except TypeError as exc:
            raise TypeError("recipients must be a sequence of RecipientPolicy") from exc
        for raw_policy in iterator:
            if len(states) >= max_recipients:
                raise ValueError("recipient count exceeds max_recipients")
            policy = _validate_policy(raw_policy)
            if policy.recipient_id in states:
                raise ValueError(f"duplicate recipient_id: {policy.recipient_id!r}")
            states[policy.recipient_id] = _RecipientState(policy)

        self._states: dict[str, _RecipientState] = states
        self._default_sender: DeliveryCallback | None = sender
        self._default_ttl_s: float = float(default_ttl_s)
        self._max_ttl_s: float = float(max_ttl_s)
        self._default_cooldown_s: float = float(default_cooldown_s)
        self._max_recipients: int = max_recipients
        self._max_seen_per_recipient: int = max_seen_per_recipient
        self._high_water_mono: float | None = None
        self._in_dispatch: bool = False

    def update_recipient(self, policy: RecipientPolicy) -> None:
        """Update an existing recipient's policy while preserving dedup and cooldown state."""
        if self._in_dispatch:
            raise RuntimeError("reentrant router mutation is not allowed")
        validated = _validate_policy(policy)
        state = self._states.get(validated.recipient_id)
        if state is None:
            raise KeyError(f"unknown recipient_id: {validated.recipient_id!r}")
        state.policy = validated

    def tracked_count(self, recipient_id: str | None = None) -> int:
        """Return currently tracked active event entries for one or all recipients."""
        if recipient_id is None:
            return sum(len(state.seen) for state in self._states.values())
        state = self._states.get(recipient_id)
        if state is None:
            raise KeyError(f"unknown recipient_id: {recipient_id!r}")
        return len(state.seen)

    def prune_expired(self, now_mono: float) -> int:
        """Advance monotonic clock and prune expired dedup entries."""
        if self._in_dispatch:
            raise RuntimeError("reentrant router mutation is not allowed")
        if not _is_finite_number(now_mono) or now_mono < 0.0:
            raise ValueError("now_mono must be a finite non-negative number")
        now = float(now_mono)
        if self._high_water_mono is not None and now < self._high_water_mono:
            raise ValueError("monotonic clock regression")
        self._high_water_mono = now
        return sum(state.prune(now) for state in self._states.values())

    def dispatch(
        self,
        event: EstimateEvent,
        *,
        now_mono: float,
        sender: DeliveryCallback | None = None,
        recipient_ids: Sequence[str] | None = None,
        local_minute: int | None = None,
    ) -> DispatchResult:
        """Synchronously route one estimate event across enabled channels per recipient."""
        if self._in_dispatch:
            return DispatchResult(event_id=None, status="failed", reason="reentrant")

        active_sender = self._default_sender if sender is None else sender
        if active_sender is None or not callable(active_sender):
            return DispatchResult(
                event_id=None, status="failed", reason="malformed_sender"
            )

        if not _is_finite_number(now_mono) or now_mono < 0.0:
            return DispatchResult(
                event_id=None, status="failed", reason="malformed_clock"
            )
        now = float(now_mono)
        if self._high_water_mono is not None and now < self._high_water_mono:
            return DispatchResult(
                event_id=None, status="failed", reason="clock_regression"
            )

        if local_minute is not None and (
            not _is_strict_int(local_minute)
            or not (0 <= local_minute < _MINUTES_PER_DAY)
        ):
            return DispatchResult(
                event_id=None, status="failed", reason="malformed_local_minute"
            )

        target_ids = self._resolve_targets(recipient_ids)
        if target_ids is None:
            return DispatchResult(
                event_id=None, status="failed", reason="malformed_recipients"
            )

        validated = self._validate_event(event)
        if validated is None:
            return DispatchResult(
                event_id=None, status="failed", reason="malformed_event"
            )
        valid_event, expires_mono, retain_until_mono = validated

        self._high_water_mono = now
        for state in self._states.values():
            state.prune(now)

        if now < valid_event.created_mono:
            return DispatchResult(
                event_id=valid_event.event_id, status="failed", reason="future_event"
            )
        if now >= expires_mono:
            return DispatchResult(
                event_id=valid_event.event_id, status="failed", reason="expired"
            )

        decisions: list[RecipientDecision] = []
        self._in_dispatch = True
        try:
            for recipient_id in target_ids:
                decisions.append(
                    self._dispatch_one(
                        event=valid_event,
                        retain_until_mono=retain_until_mono,
                        recipient_id=recipient_id,
                        now_mono=now,
                        local_minute=local_minute,
                        sender=active_sender,
                    )
                )
        finally:
            self._in_dispatch = False

        return DispatchResult(
            event_id=valid_event.event_id,
            status="ok",
            reason="routed",
            decisions=tuple(decisions),
        )

    def _resolve_targets(
        self, recipient_ids: Sequence[str] | None
    ) -> tuple[str, ...] | None:
        if recipient_ids is None:
            return tuple(self._states.keys())
        if isinstance(recipient_ids, (str, bytes)):
            return None
        try:
            iterator = iter(recipient_ids)
        except TypeError:
            return None
        raw_ids: list[str] = []
        for item in iterator:
            if len(raw_ids) >= self._max_recipients:
                return None
            if not _is_clean_text(item, max_len=_MAX_RECIPIENT_ID_LEN):
                return None
            raw_ids.append(item)
        return tuple(raw_ids)

    def _validate_event(
        self, event: object
    ) -> tuple[EstimateEvent, float, float] | None:
        if type(event) is not EstimateEvent:
            return None
        if not _is_clean_text(event.event_id, max_len=_MAX_EVENT_ID_LEN):
            return None
        if type(event.kind) is not str or event.kind not in _KIND_SET:
            return None
        if not _is_finite_number(event.created_mono) or event.created_mono < 0.0:
            return None
        ttl = self._default_ttl_s if event.ttl_s is None else event.ttl_s
        if not _is_finite_number(ttl) or not (0.0 < ttl <= self._max_ttl_s):
            return None
        created = float(event.created_mono)
        expires_mono = created + float(ttl)
        retain_until_mono = created + self._max_ttl_s
        if not math.isfinite(expires_mono) or not math.isfinite(retain_until_mono):
            return None
        return event, expires_mono, retain_until_mono

    def _quiet_reason(
        self, policy: RecipientPolicy, now_mono: float, local_minute: int | None
    ) -> str | None:
        if policy.quiet:
            return "quiet"
        if policy.quiet_until_mono is not None and now_mono < policy.quiet_until_mono:
            return "quiet"
        if policy.quiet_minutes is not None:
            if local_minute is None:
                return "quiet_clock_missing"
            start, end = policy.quiet_minutes
            if start < end:
                in_window = start <= local_minute < end
            else:
                in_window = local_minute >= start or local_minute < end
            if in_window:
                return "quiet"
        return None

    def _dispatch_one(
        self,
        *,
        event: EstimateEvent,
        retain_until_mono: float,
        recipient_id: str,
        now_mono: float,
        local_minute: int | None,
        sender: DeliveryCallback,
    ) -> RecipientDecision:
        state = self._states.get(recipient_id)
        if state is None:
            return RecipientDecision(
                recipient_id=recipient_id, status="failed", reason="unknown_recipient"
            )

        if event.event_id in state.seen:
            return RecipientDecision(
                recipient_id=recipient_id, status="suppressed", reason="duplicate"
            )

        # A full table cannot remember another ID. Reject all events up to
        # this creation time, even after space frees or consent changes.
        if (
            len(state.seen) >= self._max_seen_per_recipient
            or event.created_mono <= state.overflow_through
        ):
            state.overflow_through = max(state.overflow_through, event.created_mono)
            return RecipientDecision(
                recipient_id=recipient_id, status="suppressed", reason="capacity_full"
            )

        # Consume the valid event ID before policy checks and callbacks so policy changes,
        # reentry, exceptions, or extended-TTL replays cannot reopen it for this recipient.
        state.record_seen(event.event_id, retain_until_mono)

        policy = state.policy
        if policy.opted_out:
            return RecipientDecision(
                recipient_id=recipient_id, status="suppressed", reason="opted_out"
            )

        quiet_reason = self._quiet_reason(policy, now_mono, local_minute)
        if quiet_reason is not None:
            return RecipientDecision(
                recipient_id=recipient_id, status="suppressed", reason=quiet_reason
            )

        if not policy.channels:
            return RecipientDecision(
                recipient_id=recipient_id, status="suppressed", reason="no_channels"
            )

        if now_mono < state.cooldown_until:
            return RecipientDecision(
                recipient_id=recipient_id, status="suppressed", reason="cooldown"
            )

        cooldown_s = (
            self._default_cooldown_s
            if policy.cooldown_s is None
            else float(policy.cooldown_s)
        )
        # Arm cooldown first in case the provider accepts and then raises or
        # the caller interrupts dispatch. Only definite rejections can undo it.
        original = state.cooldown_until
        state.cooldown_until = now_mono + cooldown_s
        attempts: list[DeliveryAttempt] = []
        for index, channel in enumerate(policy.channels, start=1):
            request = DeliveryRequest(event, recipient_id, channel, index)
            outcome: Outcome
            try:
                response = sender(request)
            except Exception:  # noqa: BLE001 - a sender may have sent before raising
                outcome, reason = "uncertain", "callback_error"
            else:
                if type(response) is not str or response not in _OUTCOME_SET:
                    outcome, reason = "uncertain", "invalid_outcome"
                elif response == "accepted":
                    outcome, reason = "accepted", "accepted"
                elif response == "rejected":
                    outcome, reason = "rejected", "rejected"
                else:
                    outcome, reason = "uncertain", "uncertain"
            attempts.append(DeliveryAttempt(channel, outcome, reason))
            if outcome != "rejected":
                return RecipientDecision(
                    recipient_id,
                    outcome,
                    reason,
                    accepted_channel=channel if outcome == "accepted" else None,
                    attempts=tuple(attempts),
                )
        state.cooldown_until = original
        return RecipientDecision(
            recipient_id, "rejected", "all_rejected", attempts=tuple(attempts)
        )
