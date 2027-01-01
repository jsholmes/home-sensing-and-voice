"""Frozen synthetic person-card trial v1. See docs/person-benchmark.md."""

import json
import math
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

Kind = Literal['entry', 'dwell', 'exit']
KINDS = ('entry', 'dwell', 'exit')
LIGHTS = ('day', 'night')
COST = {
    'duplicate': 1, 'miss': 3, 'unsupported_exit': 5,
    'abstain': 1, 'late': 2, 'false_other': 2,
}


@dataclass(frozen=True)
class Event:
    kind: Kind
    at: int


@dataclass(frozen=True)
class Card:
    kind: Kind
    evidence: int
    issued: int


@dataclass(frozen=True)
class Session:
    name: str
    group: str  # shared day / related sessions, never split
    split: Literal['train', 'validation', 'test']
    light: Literal['day', 'night']
    observations: str  # one character per second, available at that tick
    reference: tuple[Event, ...]
    recording_loss_s: int | None = None

    def __post_init__(self) -> None:
        n = len(self.observations)
        if not self.name.strip() or not self.group.strip() or self.light not in LIGHTS:
            raise ValueError('invalid session metadata')
        if self.split not in ('train', 'validation', 'test'):
            raise ValueError('invalid split')
        if not n or set(self.observations) - set('.i+ox?'):
            raise ValueError('invalid observation stream')
        if self.recording_loss_s is not None and not valid_tick(self.recording_loss_s, n + 1):
            raise ValueError('invalid attributable recording loss')
        last = -1
        for event in self.reference:
            if event.kind not in KINDS or not valid_tick(event.at, n) or event.at <= last:
                raise ValueError('expected ordered, distinct reference ticks')
            last = event.at


def valid_tick(t: int, n: int) -> bool:
    return type(t) is int and 0 <= t < n


def baseline(observations: str) -> tuple[Card, ...]:
    """Issue immediately on directional evidence or three elapsed visible seconds."""
    cards = []
    entered = None
    for t, cue in enumerate(observations):
        if cue == 'i':
            cards.append(Card('entry', t, t))
            entered = t
        elif cue == 'o':
            cards.append(Card('exit', t, t))
            entered = None
        elif cue != '+':
            entered = None
        elif entered is not None and t == entered + 3:
            cards.append(Card('dwell', t, t))
    return tuple(cards)


def score(
    session: Session, cards: Sequence[Card], abstain: Sequence[int] = ()
) -> Counter[str]:
    """One-to-one matching in issue order. Count unknown time even on quiet trials."""
    stream = session.observations
    n = len(stream)
    if any(not valid_tick(t, n) for t in abstain):
        raise ValueError('invalid abstention')
    unknown = set(abstain) | {t for t, cue in enumerate(stream) if cue in 'x?'}
    counts = Counter(seconds=n, abstain=len(unknown), occluded=stream.count('x'))
    for event in session.reference:
        counts[event.kind] += 1
    used: set[Event] = set()
    seen: set[tuple[Kind, int]] = set()
    for card in sorted(cards, key=lambda c: c.issued):
        kind, t, issued = card.kind, card.evidence, card.issued
        if kind not in KINDS or not valid_tick(t, n) or not valid_tick(issued, n) or issued < t:
            raise ValueError('invalid or noncausal card')
        supported = {
            'entry': stream[t] == 'i',
            'exit': stream[t] == 'o',
            'dwell': t >= 3 and stream[t - 3:t + 1] == 'i+++',
        }[kind]
        candidates = [e for e in session.reference if e.kind == kind and 0 <= t - e.at <= 2]
        timely = [e for e in candidates if issued - e.at <= 10]
        match = next((e for e in timely if e not in used), None)
        start = t - 3 if kind == 'dwell' else t
        if not supported or any(tick in unknown for tick in range(start, t + 1)):
            counts['unsupported_exit' if kind == 'exit' else 'false_other'] += 1
        elif (kind, t) in seen:
            counts['duplicate'] += 1
        elif match is not None:
            used.add(match)
            counts[f'{kind}_hit'] += 1
            counts[f'latency_{issued - match.at}'] += 1
        elif timely:
            counts['duplicate'] += 1
        elif candidates:
            counts['late'] += 1
        else:
            counts['false_other'] += 1
        seen.add((kind, t))
    counts['hit'] = len(used)
    counts['miss'] = len(session.reference) - len(used)
    counts['false'] = len(cards) - len(used)
    counts['cost'] = sum(counts[key] * weight for key, weight in COST.items())
    return counts


def recall_lower(hits: int, trials: int) -> float | None:
    """Invert P(Binomial(trials, p) >= hits) = .05 (Clopper-Pearson)."""
    if not trials:
        return None
    if not hits:
        return 0.0
    lo, hi = 0.0, 1.0
    for _ in range(52):
        p = (lo + hi) / 2
        tail = math.fsum(
            math.exp(math.log(math.comb(trials, k)) + k * math.log(p)
                     + (trials - k) * math.log1p(-p))
            for k in range(hits, trials + 1)
        )
        if tail < .05:
            lo = p
        else:
            hi = p
    return lo


def rate_upper(errors: int, hours: float) -> float | None:
    """Invert P(Poisson(mean) <= errors) = .05, then divide by exposure."""
    if not hours:
        return None
    lo, hi = 0.0, 4.0 * (errors + 1)
    for _ in range(52):
        mean = (lo + hi) / 2
        cdf = math.fsum(math.exp(k * math.log(mean) - mean - math.lgamma(k + 1))
                        for k in range(errors + 1))
        if cdf > .05:
            lo = mean
        else:
            hi = mean
    return hi / hours


Predictor = Callable[[str], tuple[Sequence[Card], Sequence[int]]]


def immediate(stream: str) -> tuple[Sequence[Card], Sequence[int]]:
    return baseline(stream), ()


def summarize(sessions: Sequence[Session], predict: Predictor) -> dict[str, object]:
    counts: Counter[str] = Counter()
    for s in sessions:
        counts.update(score(s, *predict(s.observations)))
    groups = len({s.group for s in sessions})
    correlated = (groups < len(sessions) or counts['duplicate'] > 0
                  or any(len(s.reference) > 1 for s in sessions))
    trials = counts['hit'] + counts['miss']
    hours = (counts['seconds'] - counts['abstain']) / 3600
    # Withhold independent-sample bounds on clustered trials, even on perfect runs.
    latencies = [t for t in range(11) for _ in range(counts[f'latency_{t}'])]
    return {
        'sessions': len(sessions), 'groups': groups, 'correlated': correlated,
        'events': {k: {'total': counts[k], 'hit': counts[f'{k}_hit']} for k in KINDS},
        'counts': {k: counts[k] for k in (*COST, 'false', 'hit', 'cost', 'seconds', 'occluded')},
        'recall': counts['hit'] / trials if trials else None,
        'recall_lower95': None if correlated else recall_lower(counts['hit'], trials),
        'covered_hours': hours,
        'false_per_hour': counts['false'] / hours if hours else None,
        'false_upper95_per_hour': None if correlated else rate_upper(counts['false'], hours),
        'insufficient_trials': correlated or trials < 29,
        'insufficient_exposure': correlated or hours < -math.log(.05) / .1,
        'p95_latency_s': latencies[math.ceil(.95 * len(latencies)) - 1] if latencies else None,
        'recording_loss_s': (
            sum(s.recording_loss_s or 0 for s in sessions)
            if sessions and all(s.recording_loss_s is not None for s in sessions) else None
        ),
        'known_loss_sessions': sum(bool(s.recording_loss_s) for s in sessions),
    }


def report(sessions: Sequence[Session], predict: Predictor = immediate) -> dict[str, object]:
    names: set[str] = set()
    splits: dict[str, str] = {}
    for s in sessions:
        if s.name in names or splits.setdefault(s.group, s.split) != s.split:
            raise ValueError('repeated session or group leakage')
        names.add(s.name)
    return {
        'field_targets': {'recall_lower95': .9, 'false_upper95_per_hour': .1,
                          'p95_latency_s': 5, 'recording_loss_s': 0},
        'benchmark': 'synthetic-person-v1', 'promotion_allowed': False, 'weights': COST,
        'test': {
            light: summarize([s for s in sessions if s.split == 'test' and s.light == light], predict)
            for light in LIGHTS
        },
    }


DEMO = (
    Session('visible', 'a', 'test', 'day', '.i++++o..',
            (Event('entry', 1), Event('dwell', 4), Event('exit', 6))),
    Session('echo', 'a', 'test', 'day', 'ii..', (Event('entry', 0),)),
    Session('hidden', 'b', 'test', 'night', '.i+x?+..',
            (Event('entry', 1), Event('dwell', 4), Event('exit', 6))),
    Session('quiet', 'c', 'test', 'night', '....o...', ()),
)

if __name__ == '__main__':
    print(json.dumps(report(DEMO), indent=2, sort_keys=True, allow_nan=False))
