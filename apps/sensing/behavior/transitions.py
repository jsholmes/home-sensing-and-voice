"""Causal estimates of possible nap and wake transitions from one fixed view.

An offline behavioral heuristic with untested, provisional durations. It cannot
establish sleep and is not a medical or safety monitor. Inputs are cues computed
elsewhere, nominally once per second. Nothing is stored beyond the current run.

Rules, all applied to consecutive usable samples:
- Closed eyes with explicitly low motion support a nap. Open eyes support awake,
  moving or not. Motion alone supports nothing. Any interruption restarts a run.
- The first state confirmed after a reset is a silent baseline. A nap event needs
  a previous empty or awake state. A wake event needs a previous nap.
- Leaving the view is never a wake. One clearly empty sample retires a nap or
  awake baseline at once, so whatever is confirmed after a return is silent
  unless the empty view was itself confirmed first.
- Each interval between samples covers at most one second. A run confirms only
  if at least 80% of its elapsed time is covered, so bursts cannot offset gaps.
- A short loss of eye detail reports unknown. Losing track of the occupant
  discards the baseline immediately, since a transfer could have gone unseen.
- Prolonged ambiguity, stale or frozen video, a gap, a scene change, a new
  epoch or a time jump resets all.
"""

from dataclasses import dataclass
from typing import Literal, get_args

NAP_S = 120.0
AWAKE_S = 30.0
EMPTY_S = 10.0
MAX_STEP_S = 3.0  # Larger intervals between samples are discontinuities.
MAX_UNSEEN_S = 30.0  # Longest wait between samples with clear cues.
MAX_COVER_S = 1.0  # Most time one interval can cover, at the nominal 1 Hz.
MIN_COVERAGE = 0.8  # Covered share of the whole run.

Quality = Literal["ok", "gap", "blocked", "scene_change", "frozen", "stale"]
Eyes = Literal["open", "closed", "unknown"]
Candidate = Literal["possible_nap", "possible_awake"]
Stable = Literal["empty", "possible_nap", "possible_awake"]
State = Literal["unknown", "empty", "possible_nap", "possible_awake"]
Event = Literal["nap", "wake"]
Reason = Literal[
    "supported",  # Current cues support the reported state.
    "confirming",  # A possible nap or awake run is still too short.
    "confirming_empty",
    "sparse",  # Long enough, but too few samples to confirm.
    "moving",  # Closed eyes with movement. Holds a nap, never starts one.
    "motion_unknown",
    "eyes_unknown",
    "not_visible",  # Presence could not be determined.
    "conflict",  # Eye cues without a visible subject.
    "out_of_order",  # Duplicate or old sample, ignored.
    "discontinuity",  # New epoch or time jump. This sample starts afresh.
    "gap",
    "blocked",
    "scene_change",
    "frozen",
    "stale",
]
_NEEDED: dict[Stable, float] = {
    "empty": EMPTY_S,
    "possible_nap": NAP_S,
    "possible_awake": AWAKE_S,
}


@dataclass(frozen=True, slots=True)
class Estimate:
    state: State
    reason: Reason
    candidate: Candidate | None = None
    evidence_s: float = 0.0  # Unbroken support for candidate, otherwise for state.
    event: Event | None = None  # Set only on the confirming sample.
    since: float | None = None  # First support for state, before confirmation.


class TransitionDetector:
    """Feed samples in order of receipt. One instance per view, not thread-safe."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        """Forget everything, including the last accepted epoch and sequence."""
        self._last: tuple[int, int, float] | None = None
        self._forget()

    def _forget(self) -> None:
        self._stable: Stable | None = None
        self._since: float | None = None
        self._clear_at: float | None = None
        self._stop_run()

    def _stop_run(self) -> None:
        self._run: Stable | None = None
        self._run_start = 0.0
        self._covered = 0.0

    def observe(
        self,
        *,
        at: float,
        epoch: int,
        seq: int,
        quality: Quality,
        present: bool | None,
        eyes: Eyes,
        moving: bool | None,
    ) -> Estimate:
        """Estimate from samples so far. Malformed input raises, changing nothing.

        at is local monotonic receipt time in seconds. seq increases within an
        epoch, and epoch increases when the source restarts.
        """
        if type(at) not in (int, float) or not 0 <= at < 1e12:
            raise ValueError("at must be finite nonnegative seconds")
        if any(type(n) is not int or n < 0 for n in (epoch, seq)):
            raise ValueError("epoch and seq must be nonnegative integers")
        if quality not in get_args(Quality) or eyes not in get_args(Eyes):
            raise ValueError("unknown quality or eyes value")
        if any(v is not None and type(v) is not bool for v in (present, moving)):
            raise ValueError("present and moving must be booleans or None")

        at = float(at)
        jumped = False
        step = 0.0
        failed = quality in ("gap", "scene_change", "frozen", "stale", "blocked")
        if self._last is not None:
            last_epoch, last_seq, last_at = self._last
            # A source watchdog may have no new frame number to report.
            if failed and (epoch, seq) == (last_epoch, last_seq) and at >= last_at:
                self._forget()
                return Estimate("unknown", quality)
            if (epoch, seq) <= (last_epoch, last_seq):
                return Estimate("unknown", "out_of_order")
            step = at - last_at
            jumped = epoch != last_epoch or not 0 <= step <= MAX_STEP_S
        self._last = epoch, seq, at
        if (
            jumped
            or failed
            or (self._clear_at is not None and at - self._clear_at > MAX_UNSEEN_S)
        ):
            self._forget()

        lost: Reason | None = None
        if quality != "ok":
            lost = quality
        elif present is not True and eyes != "unknown":
            lost = "conflict"
        elif present is None:
            lost = "not_visible"
        elif present and eyes == "unknown":
            lost = "eyes_unknown"
        if lost is not None:
            self._stop_run()
            # A hidden face still shows continuous occupancy. Other losses do not.
            if lost != "eyes_unknown":
                self._forget()
            return Estimate("unknown", "discontinuity" if jumped else lost)

        support: Stable
        reason: Reason
        if not present:
            support = "empty"
        elif eyes == "open":
            support = "possible_awake"
        elif moving is False:
            support = "possible_nap"
        else:
            self._stop_run()
            if moving and self._stable == "possible_nap":
                return Estimate("possible_nap", "moving", since=self._since)
            reason = "moving" if moving else "motion_unknown"
            return Estimate("unknown", "discontinuity" if jumped else reason)

        self._clear_at = at
        if support == "empty" and self._stable != "empty":
            self._stable = self._since = None
        if support == self._run:
            self._covered += min(step, MAX_COVER_S)
        else:
            self._run, self._run_start, self._covered = support, at, 0.0
            if support == self._stable == "empty":
                self._since = at  # Someone was visible since the last empty view.
        evidence = at - self._run_start

        event: Event | None = None
        long_enough = evidence >= _NEEDED[support]
        if (
            support != self._stable
            and long_enough
            and self._covered >= MIN_COVERAGE * evidence
        ):
            if support == "possible_nap" and self._stable is not None:
                event = "nap"
            elif support == "possible_awake" and self._stable == "possible_nap":
                event = "wake"
            self._stable, self._since = support, self._run_start

        if support == self._stable:
            return Estimate(support, "supported", None, evidence, event, self._since)
        reason = "confirming_empty" if support == "empty" else "confirming"
        if long_enough:
            # Withdraw the baseline itself, not just its displayed state. A
            # later dense run may confirm a new baseline silently.
            self._stable = self._since = None
            reason = "sparse"
        elif jumped:
            reason = "discontinuity"
        if support == "empty":
            return Estimate("unknown", reason)
        # An occupied view is no longer empty, but an earlier nap or awake state
        # stands until the opposite is confirmed or has been contradicted for as
        # long as confirmation takes without enough samples.
        held = None if self._stable == "empty" else self._stable
        return Estimate(
            held or "unknown",
            reason,
            support,
            evidence,
            since=self._since if held else None,
        )
