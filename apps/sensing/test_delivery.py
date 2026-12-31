"""Synthetic offline tests for apps.sensing.behavior.delivery."""

from __future__ import annotations

import itertools
import unittest

from apps.sensing.behavior.delivery import (
    CHANNELS,
    DeliveryRequest,
    DeliveryRouter,
    EstimateEvent,
    RecipientPolicy,
)


def make_event(
    event_id: str = "evt-1",
    *,
    kind: str = "nap",
    created_mono: float = 100.0,
    ttl_s: float | None = 60.0,
) -> EstimateEvent:
    return EstimateEvent(
        event_id=event_id,
        kind=kind,  # type: ignore[arg-type]
        created_mono=created_mono,
        ttl_s=ttl_s,
    )


class DeliveryRouterTest(unittest.TestCase):
    def test_channel_order_fallback_and_outcomes(self) -> None:
        calls: list[tuple[str, str, int]] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.channel, req.attempt))
            if req.recipient_id == "a":
                return "accepted" if req.channel == "messages" else "rejected"
            if req.recipient_id == "b":
                return "uncertain" if req.channel == "web" else "accepted"
            return "rejected"

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion", "messages", "web")),
                RecipientPolicy("b", channels=("web", "companion", "messages")),
                RecipientPolicy("c", channels=CHANNELS),
            ),
            default_cooldown_s=30.0,
        )
        res = router.dispatch(
            make_event("evt-1", kind="wake"), now_mono=105.0, sender=sender
        )
        self.assertEqual(res.status, "ok")
        by_id = {d.recipient_id: d for d in res.decisions}

        # Recipient a: companion rejected -> fallback to messages accepted -> web not tried.
        self.assertEqual(by_id["a"].status, "accepted")
        self.assertEqual(by_id["a"].accepted_channel, "messages")
        self.assertEqual(
            [a.channel for a in by_id["a"].attempts], ["companion", "messages"]
        )

        # Recipient b: web uncertain -> NO fallback to companion/messages.
        self.assertEqual(by_id["b"].status, "uncertain")
        self.assertEqual(by_id["b"].reason, "uncertain")
        self.assertIsNone(by_id["b"].accepted_channel)
        self.assertEqual([a.channel for a in by_id["b"].attempts], ["web"])

        # Recipient c: all rejected -> definitely not sent.
        self.assertEqual(by_id["c"].status, "rejected")
        self.assertEqual(by_id["c"].reason, "all_rejected")
        self.assertEqual(
            [a.channel for a in by_id["c"].attempts], ["companion", "messages", "web"]
        )

        self.assertEqual(
            calls,
            [
                ("a", "companion", 1),
                ("a", "messages", 2),
                ("b", "web", 1),
                ("c", "companion", 1),
                ("c", "messages", 2),
                ("c", "web", 3),
            ],
        )

    def test_opt_out_and_policy_update_preserve_state(self) -> None:
        calls: list[str] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append(f"{req.recipient_id}:{req.channel}")
            return "accepted"

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion",), opted_out=True),
                RecipientPolicy("b", channels=("web",)),
            ),
            sender=sender,
            default_cooldown_s=50.0,
        )
        r1 = router.dispatch(make_event("evt-1"), now_mono=100.0)
        by_id = {d.recipient_id: d for d in r1.decisions}
        self.assertEqual(
            (by_id["a"].status, by_id["a"].reason), ("suppressed", "opted_out")
        )
        self.assertEqual(by_id["b"].status, "accepted")
        self.assertEqual(calls, ["b:web"])

        # Opting b out and back in preserves dedup and cooldown state.
        router.update_recipient(RecipientPolicy("b", channels=("web",), opted_out=True))
        router.update_recipient(
            RecipientPolicy("b", channels=("web",), opted_out=False)
        )
        r2 = router.dispatch(make_event("evt-1"), now_mono=110.0, recipient_ids=("b",))
        self.assertEqual(
            (r2.decisions[0].status, r2.decisions[0].reason),
            ("suppressed", "duplicate"),
        )
        r3 = router.dispatch(make_event("evt-2"), now_mono=110.0, recipient_ids=("b",))
        self.assertEqual(
            (r3.decisions[0].status, r3.decisions[0].reason), ("suppressed", "cooldown")
        )

    def test_quiet_flag_monotonic_window_and_daily_wraparound(self) -> None:
        calls: list[tuple[str, str]] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.event.event_id))
            return "accepted"

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("flag_q", channels=("web",), quiet=True),
                RecipientPolicy("mono_q", channels=("web",), quiet_until_mono=150.0),
                RecipientPolicy("day_q", channels=("web",), quiet_minutes=(780, 900)),
                RecipientPolicy(
                    "night_q", channels=("web",), quiet_minutes=(1320, 420)
                ),
                RecipientPolicy("open", channels=("web",)),
            ),
            sender=sender,
            default_cooldown_s=0.0,
        )

        # Missing local_minute fails closed for recipients with quiet_minutes only.
        r1 = router.dispatch(make_event("e1", created_mono=100.0), now_mono=110.0)
        d1 = {d.recipient_id: (d.status, d.reason) for d in r1.decisions}
        self.assertEqual(d1["flag_q"], ("suppressed", "quiet"))
        self.assertEqual(d1["mono_q"], ("suppressed", "quiet"))
        self.assertEqual(d1["day_q"], ("suppressed", "quiet_clock_missing"))
        self.assertEqual(d1["night_q"], ("suppressed", "quiet_clock_missing"))
        self.assertEqual(d1["open"], ("accepted", "accepted"))

        # Overnight quiet window: 23:00 (1380) and 06:59 (419) quiet; 07:00 (420) allowed.
        r2 = router.dispatch(
            make_event("e2", created_mono=140.0), now_mono=150.0, local_minute=1380
        )
        d2 = {d.recipient_id: (d.status, d.reason) for d in r2.decisions}
        self.assertEqual(
            d2["mono_q"], ("accepted", "accepted")
        )  # now == quiet_until_mono
        self.assertEqual(d2["day_q"], ("accepted", "accepted"))
        self.assertEqual(d2["night_q"], ("suppressed", "quiet"))

        r3 = router.dispatch(
            make_event("e3", created_mono=150.0), now_mono=151.0, local_minute=419
        )
        d3 = {d.recipient_id: (d.status, d.reason) for d in r3.decisions}
        self.assertEqual(d3["night_q"], ("suppressed", "quiet"))

        r4 = router.dispatch(
            make_event("e4", created_mono=151.0), now_mono=152.0, local_minute=420
        )
        d4 = {d.recipient_id: (d.status, d.reason) for d in r4.decisions}
        self.assertEqual(d4["night_q"], ("accepted", "accepted"))

        # Same-day window boundaries: 780 quiet, 900 allowed.
        r5 = router.dispatch(
            make_event("e5", created_mono=152.0),
            now_mono=153.0,
            recipient_ids=("day_q",),
            local_minute=780,
        )
        self.assertEqual(
            (r5.decisions[0].status, r5.decisions[0].reason), ("suppressed", "quiet")
        )
        r6 = router.dispatch(
            make_event("e6", created_mono=153.0),
            now_mono=154.0,
            recipient_ids=("day_q",),
            local_minute=900,
        )
        self.assertEqual(r6.decisions[0].status, "accepted")

    def test_monotonic_ttl_and_clock_regression(self) -> None:
        calls: list[str] = []
        router = DeliveryRouter(
            recipients=(RecipientPolicy("a", channels=("companion",)),),
            sender=lambda req: (calls.append(req.event.event_id), "accepted")[1],
            default_ttl_s=30.0,
            max_ttl_s=60.0,
            default_cooldown_s=0.0,
        )

        # Future event fails closed.
        future = router.dispatch(
            make_event("e-future", created_mono=200.0, ttl_s=10.0), now_mono=199.0
        )
        self.assertEqual((future.status, future.reason), ("failed", "future_event"))

        # Exact expiry boundary (created + ttl == now) fails closed.
        exact_exp = router.dispatch(
            make_event("e-exp", created_mono=170.0, ttl_s=30.0), now_mono=200.0
        )
        self.assertEqual((exact_exp.status, exact_exp.reason), ("failed", "expired"))

        # Default TTL used when ttl_s=None.
        valid = router.dispatch(
            make_event("e-ok", created_mono=180.0, ttl_s=None), now_mono=209.9
        )
        self.assertEqual(valid.status, "ok")
        self.assertEqual(valid.decisions[0].status, "accepted")

        # Past freshness TTL (210.0) but before created_mono + max_ttl_s (240.0):
        # original event is expired, and entry stays retained until 240.0.
        self.assertEqual(router.prune_expired(210.0), 0)
        self.assertEqual(router.tracked_count(), 1)
        expired = router.dispatch(
            make_event("e-ok", created_mono=180.0, ttl_s=None), now_mono=210.0
        )
        self.assertEqual((expired.status, expired.reason), ("failed", "expired"))

        # Advance to created_mono + max_ttl_s (240.0), prune, then verify clock regression fails closed.
        self.assertEqual(router.prune_expired(240.0), 1)
        self.assertEqual(router.tracked_count(), 0)
        regressed = router.dispatch(
            make_event("e-ok", created_mono=180.0, ttl_s=None), now_mono=205.0
        )
        self.assertEqual(
            (regressed.status, regressed.reason), ("failed", "clock_regression")
        )
        expired_max = router.dispatch(
            make_event("e-ok", created_mono=180.0, ttl_s=60.0), now_mono=240.0
        )
        self.assertEqual(
            (expired_max.status, expired_max.reason), ("failed", "expired")
        )
        self.assertEqual(calls, ["e-ok"])

    def test_extended_ttl_replay_fails_closed_until_max_ttl(self) -> None:
        calls: list[str] = []
        router = DeliveryRouter(
            recipients=(RecipientPolicy("a", channels=("companion",)),),
            sender=lambda req: (calls.append(req.event.event_id), "accepted")[1],
            default_ttl_s=10.0,
            max_ttl_s=100.0,
            default_cooldown_s=0.0,
        )

        # Deliver e1 with short ttl_s=10.0 (fresh until 110.0, retained until 200.0).
        first = router.dispatch(
            make_event("e1", created_mono=100.0, ttl_s=10.0), now_mono=100.0
        )
        self.assertEqual(first.decisions[0].status, "accepted")

        # After original ttl_s expires (t=115.0), replaying same event_id + created_mono
        # with extended ttl_s=60.0 MUST fail closed as duplicate (never delivered twice).
        extended = router.dispatch(
            make_event("e1", created_mono=100.0, ttl_s=60.0), now_mono=115.0
        )
        self.assertEqual(
            (extended.decisions[0].status, extended.decisions[0].reason),
            ("suppressed", "duplicate"),
        )
        self.assertEqual(router.tracked_count("a"), 1)

        # At created_mono + max_ttl_s (t=200.0), retention expires and ANY valid ttl_s <= max_ttl_s is expired.
        self.assertEqual(router.prune_expired(200.0), 1)
        self.assertEqual(router.tracked_count("a"), 0)
        at_max = router.dispatch(
            make_event("e1", created_mono=100.0, ttl_s=100.0), now_mono=200.0
        )
        self.assertEqual((at_max.status, at_max.reason), ("failed", "expired"))
        self.assertEqual(calls, ["e1"])

    def test_overflowed_event_cannot_reappear_after_enabling_a_recipient(self):
        calls = []
        router = DeliveryRouter(
            (RecipientPolicy("a", channels=("web",), opted_out=True),),
            max_seen_per_recipient=1,
            max_ttl_s=60,
            default_ttl_s=60,
            sender=lambda request: calls.append(request.event.event_id) or "accepted",
        )
        router.dispatch(make_event("first", created_mono=0), now_mono=0)
        overflow = make_event("second", created_mono=50)
        self.assertEqual(
            router.dispatch(overflow, now_mono=50).decisions[0].reason, "capacity_full"
        )
        router.update_recipient(RecipientPolicy("a", channels=("web",)))
        self.assertEqual(
            router.dispatch(overflow, now_mono=60).decisions[0].status, "suppressed"
        )
        router.dispatch(make_event("third", created_mono=61), now_mono=61)
        self.assertEqual(calls, ["third"])

    def test_suppressed_events_consume_id_and_fail_closed_at_capacity(self) -> None:
        calls: list[tuple[str, str]] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.event.event_id))
            return "accepted"

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("opt", channels=("companion",), opted_out=True),
                RecipientPolicy("quiet_r", channels=("companion",), quiet=True),
                RecipientPolicy(
                    "quiet_until", channels=("companion",), quiet_until_mono=120.0
                ),
                RecipientPolicy(
                    "quiet_hr", channels=("companion",), quiet_minutes=(1320, 420)
                ),
                RecipientPolicy("no_ch", channels=()),
                RecipientPolicy("cd_r", channels=("companion",), cooldown_s=30.0),
                RecipientPolicy("peer", channels=("web",)),
            ),
            sender=sender,
            default_ttl_s=60.0,
            max_ttl_s=60.0,
            default_cooldown_s=0.0,
            max_seen_per_recipient=2,
        )

        # Trigger cooldown on cd_r with seed event.
        seed = router.dispatch(
            make_event("seed", created_mono=100.0),
            now_mono=100.0,
            recipient_ids=("cd_r",),
        )
        self.assertEqual(seed.decisions[0].status, "accepted")

        # Suppress evt-sup across opt-out, quiet, quiet_until_mono, quiet_clock_missing, no_channels, and cooldown.
        ev = make_event("evt-sup", created_mono=101.0, ttl_s=60.0)
        r1 = router.dispatch(
            ev,
            now_mono=101.0,
            recipient_ids=(
                "opt",
                "quiet_r",
                "quiet_until",
                "quiet_hr",
                "no_ch",
                "cd_r",
            ),
        )
        self.assertEqual(
            [(d.recipient_id, d.status, d.reason) for d in r1.decisions],
            [
                ("opt", "suppressed", "opted_out"),
                ("quiet_r", "suppressed", "quiet"),
                ("quiet_until", "suppressed", "quiet"),
                ("quiet_hr", "suppressed", "quiet_clock_missing"),
                ("no_ch", "suppressed", "no_channels"),
                ("cd_r", "suppressed", "cooldown"),
            ],
        )

        # Relax all policies and advance past quiet_until_mono (120.0) and cooldown (130.0);
        # replaying evt-sup MUST fail closed as duplicate.
        router.update_recipient(
            RecipientPolicy("opt", channels=("companion",), opted_out=False)
        )
        router.update_recipient(
            RecipientPolicy("quiet_r", channels=("companion",), quiet=False)
        )
        router.update_recipient(RecipientPolicy("no_ch", channels=("companion",)))
        r2 = router.dispatch(
            ev,
            now_mono=131.0,
            recipient_ids=(
                "opt",
                "quiet_r",
                "quiet_until",
                "quiet_hr",
                "no_ch",
                "cd_r",
            ),
            local_minute=600,
        )
        self.assertEqual(
            [(d.recipient_id, d.status, d.reason) for d in r2.decisions],
            [
                ("opt", "suppressed", "duplicate"),
                ("quiet_r", "suppressed", "duplicate"),
                ("quiet_until", "suppressed", "duplicate"),
                ("quiet_hr", "suppressed", "duplicate"),
                ("no_ch", "suppressed", "duplicate"),
                ("cd_r", "suppressed", "duplicate"),
            ],
        )

        # Unrelated peer recipient still delivers evt-sup independently.
        r_peer = router.dispatch(ev, now_mono=131.0, recipient_ids=("peer",))
        self.assertEqual(r_peer.decisions[0].status, "accepted")
        self.assertEqual(calls, [("cd_r", "seed"), ("peer", "evt-sup")])

        # Suppressed recipient at capacity (cd_r already holds seed + evt-sup == 2) fails closed as capacity_full.
        router.update_recipient(
            RecipientPolicy(
                "cd_r", channels=("companion",), opted_out=True, cooldown_s=30.0
            )
        )
        at_cap = router.dispatch(
            make_event("evt-cap", created_mono=132.0),
            now_mono=132.0,
            recipient_ids=("cd_r",),
        )
        self.assertEqual(
            (at_cap.decisions[0].status, at_cap.decisions[0].reason),
            ("suppressed", "capacity_full"),
        )
        self.assertEqual(router.tracked_count("cd_r"), 2)
        # Retained evt-sup is still not reopened.
        still_dup = router.dispatch(ev, now_mono=133.0, recipient_ids=("cd_r",))
        self.assertEqual(
            (still_dup.decisions[0].status, still_dup.decisions[0].reason),
            ("suppressed", "duplicate"),
        )

    def test_at_most_once_per_event_and_recipient_independence(self) -> None:
        calls: list[tuple[str, str]] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.event.event_id))
            return "accepted"

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion",)),
                RecipientPolicy("b", channels=("messages",)),
            ),
            sender=sender,
            default_cooldown_s=0.0,
        )
        ev = make_event("evt-shared", created_mono=100.0, ttl_s=60.0)

        # Duplicate recipient id in one call delivers at most once to a.
        r1 = router.dispatch(ev, now_mono=101.0, recipient_ids=("a", "a"))
        self.assertEqual([d.status for d in r1.decisions], ["accepted", "suppressed"])
        self.assertEqual(r1.decisions[1].reason, "duplicate")

        # Same event can still deliver independently to b.
        r2 = router.dispatch(ev, now_mono=102.0, recipient_ids=("b",))
        self.assertEqual(r2.decisions[0].status, "accepted")

        # Replaying to both suppresses both.
        r3 = router.dispatch(ev, now_mono=103.0)
        self.assertEqual(
            [(d.recipient_id, d.status, d.reason) for d in r3.decisions],
            [
                ("a", "suppressed", "duplicate"),
                ("b", "suppressed", "duplicate"),
            ],
        )
        self.assertEqual(calls, [("a", "evt-shared"), ("b", "evt-shared")])

    def test_repeated_event_after_rejected_or_uncertain_fails_closed(self) -> None:
        outcomes = iter(["rejected", "uncertain"])
        calls: list[str] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append(f"{req.event.event_id}:{req.channel}")
            return next(outcomes)

        router = DeliveryRouter(
            recipients=(RecipientPolicy("a", channels=("companion",)),),
            sender=sender,
            default_cooldown_s=0.0,
        )
        e1 = make_event("e-rej", created_mono=10.0, ttl_s=60.0)
        e2 = make_event("e-unc", created_mono=10.0, ttl_s=60.0)

        self.assertEqual(
            router.dispatch(e1, now_mono=11.0).decisions[0].status, "rejected"
        )
        self.assertEqual(
            router.dispatch(e1, now_mono=12.0).decisions[0].reason, "duplicate"
        )
        self.assertEqual(
            router.dispatch(e2, now_mono=13.0).decisions[0].status, "uncertain"
        )
        self.assertEqual(
            router.dispatch(e2, now_mono=14.0).decisions[0].reason, "duplicate"
        )
        self.assertEqual(calls, ["e-rej:companion", "e-unc:companion"])

    def test_per_recipient_cooldown_and_rejected_does_not_start_cooldown(self) -> None:
        mode = {"a": "rejected", "b": "accepted"}
        calls: list[tuple[str, str]] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.event.event_id))
            return mode[req.recipient_id]

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion",), cooldown_s=40.0),
                RecipientPolicy("b", channels=("companion",), cooldown_s=10.0),
            ),
            sender=sender,
        )

        # At t=100: a is rejected (no cooldown), b is accepted (cooldown until 110).
        r1 = router.dispatch(make_event("e1", created_mono=100.0), now_mono=100.0)
        self.assertEqual([d.status for d in r1.decisions], ["rejected", "accepted"])

        # At t=105: a can now receive (cooldown was NOT started on rejected); b is in cooldown.
        mode["a"] = "accepted"
        r2 = router.dispatch(make_event("e2", created_mono=105.0), now_mono=105.0)
        self.assertEqual(
            [(d.recipient_id, d.status, d.reason) for d in r2.decisions],
            [
                ("a", "accepted", "accepted"),
                ("b", "suppressed", "cooldown"),
            ],
        )

        # At t=110: a still in cooldown (until 145); b cooldown elapsed (110 == 110).
        r3 = router.dispatch(make_event("e3", created_mono=110.0), now_mono=110.0)
        self.assertEqual(
            [(d.recipient_id, d.status, d.reason) for d in r3.decisions],
            [
                ("a", "suppressed", "cooldown"),
                ("b", "accepted", "accepted"),
            ],
        )
        self.assertEqual(calls, [("a", "e1"), ("b", "e1"), ("a", "e2"), ("b", "e3")])

    def test_uncertain_starts_cooldown(self) -> None:
        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion", "web"), cooldown_s=20.0),
            ),
            sender=lambda _req: "uncertain",
        )
        r1 = router.dispatch(make_event("e1", created_mono=10.0), now_mono=10.0)
        self.assertEqual(r1.decisions[0].status, "uncertain")
        r2 = router.dispatch(make_event("e2", created_mono=15.0), now_mono=15.0)
        self.assertEqual(
            (r2.decisions[0].status, r2.decisions[0].reason), ("suppressed", "cooldown")
        )

    def test_bounded_capacity_cannot_reopen_still_valid_event(self) -> None:
        calls: list[tuple[str, str]] = []

        def sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.event.event_id))
            return "accepted"

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion",)),
                RecipientPolicy("b", channels=("web",)),
            ),
            sender=sender,
            default_ttl_s=50.0,
            max_ttl_s=50.0,
            default_cooldown_s=0.0,
            max_seen_per_recipient=2,
        )

        # Insert later-created e1 (retained until 160) before earlier-created e2 (short ttl=10, retained until 150).
        e1 = make_event("e1", created_mono=110.0, ttl_s=50.0)
        e2 = make_event("e2", created_mono=100.0, ttl_s=20.0)
        self.assertEqual(
            router.dispatch(e1, now_mono=115.0, recipient_ids=("a",))
            .decisions[0]
            .status,
            "accepted",
        )
        self.assertEqual(
            router.dispatch(e2, now_mono=115.0, recipient_ids=("a",))
            .decisions[0]
            .status,
            "accepted",
        )
        self.assertEqual(router.tracked_count("a"), 2)

        # Flood new events while both e1 and e2 are retained: fail closed, never evict.
        for i in range(5):
            flood = router.dispatch(
                make_event(f"flood-{i}", created_mono=116.0, ttl_s=50.0),
                now_mono=116.0,
                recipient_ids=("a",),
            )
            self.assertEqual(
                (flood.decisions[0].status, flood.decisions[0].reason),
                ("suppressed", "capacity_full"),
            )
        self.assertEqual(router.tracked_count("a"), 2)

        # Recipient b is completely unaffected by a's full table.
        b_res = router.dispatch(
            make_event("b-1", created_mono=116.0, ttl_s=50.0),
            now_mono=116.0,
            recipient_ids=("b",),
        )
        self.assertEqual(b_res.decisions[0].status, "accepted")

        # At t=125: e2's freshness TTL (120) passed, yet e2 stays retained until 150 (created + max_ttl_s),
        # so extended-TTL replay of e2 is blocked as duplicate and capacity remains full.
        self.assertEqual(
            router.dispatch(
                make_event("e2", created_mono=100.0, ttl_s=50.0),
                now_mono=125.0,
                recipient_ids=("a",),
            )
            .decisions[0]
            .reason,
            "duplicate",
        )
        self.assertEqual(
            router.dispatch(
                make_event("too-soon", created_mono=125.0, ttl_s=50.0),
                now_mono=125.0,
                recipient_ids=("a",),
            )
            .decisions[0]
            .reason,
            "capacity_full",
        )

        # At t=150 (e2.created_mono + max_ttl_s): e2 is pruned from the min-heap even though inserted second,
        # freeing one slot while e1 (retained until 160) stays protected.
        e3 = make_event("e3", created_mono=150.0, ttl_s=50.0)
        self.assertEqual(
            router.dispatch(e3, now_mono=150.0, recipient_ids=("a",))
            .decisions[0]
            .status,
            "accepted",
        )
        self.assertEqual(router.tracked_count("a"), 2)

        # e1 is STILL deduplicated even if replayed with a newer created_mono while retained; e2 is expired even at max_ttl_s.
        self.assertEqual(
            router.dispatch(e1, now_mono=151.0, recipient_ids=("a",))
            .decisions[0]
            .reason,
            "duplicate",
        )
        self.assertEqual(
            router.dispatch(
                make_event("e1", created_mono=151.0, ttl_s=50.0),
                now_mono=151.0,
                recipient_ids=("a",),
            )
            .decisions[0]
            .reason,
            "duplicate",
        )
        self.assertEqual(
            router.dispatch(
                make_event("e2", created_mono=100.0, ttl_s=50.0),
                now_mono=151.0,
                recipient_ids=("a",),
            ).reason,
            "expired",
        )
        self.assertEqual(calls, [("a", "e1"), ("a", "e2"), ("b", "b-1"), ("a", "e3")])

    def test_callback_reentry_cannot_double_dispatch_or_mutate(self) -> None:
        calls: list[tuple[str, str]] = []
        nested_results = []
        e1 = make_event("e1", created_mono=10.0, ttl_s=60.0)
        e2 = make_event("e2", created_mono=10.0, ttl_s=60.0)

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion", "web")),
                RecipientPolicy("b", channels=("messages",)),
            ),
            default_cooldown_s=0.0,
        )

        def reentrant_sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.event.event_id))
            nested_results.append(
                router.dispatch(e1, now_mono=11.0, sender=reentrant_sender)
            )
            nested_results.append(
                router.dispatch(e2, now_mono=11.0, sender=reentrant_sender)
            )
            return "accepted"

        outer = router.dispatch(
            e1, now_mono=11.0, sender=reentrant_sender, recipient_ids=("a",)
        )
        self.assertEqual(outer.status, "ok")
        self.assertEqual(outer.decisions[0].status, "accepted")
        self.assertEqual(calls, [("a", "e1")])
        self.assertEqual(
            [(r.status, r.reason) for r in nested_results],
            [
                ("failed", "reentrant"),
                ("failed", "reentrant"),
            ],
        )

        # Reentrant policy mutation fails closed inside callback without fallback or wedging router.
        def mutating_sender(_req: DeliveryRequest) -> str:
            router.update_recipient(RecipientPolicy("b", channels=("web",)))
            return "accepted"

        mut_res = router.dispatch(
            e2, now_mono=12.0, sender=mutating_sender, recipient_ids=("a",)
        )
        self.assertEqual(
            (mut_res.decisions[0].status, mut_res.decisions[0].reason),
            ("uncertain", "callback_error"),
        )
        self.assertEqual(len(mut_res.decisions[0].attempts), 1)

        # Reentrant dispatch followed by "rejected" still falls back cleanly once.
        fallback_calls: list[tuple[str, str]] = []
        reentry_on_reject = []
        e3 = make_event("e3", created_mono=14.0, ttl_s=60.0)

        def reject_then_accept(req: DeliveryRequest) -> str:
            fallback_calls.append((req.recipient_id, req.channel))
            if req.channel == "companion":
                reentry_on_reject.append(
                    router.dispatch(
                        e3,
                        now_mono=14.0,
                        sender=reject_then_accept,
                        recipient_ids=("a",),
                    )
                )
                return "rejected"
            return "accepted"

        fb = router.dispatch(
            e3, now_mono=14.0, sender=reject_then_accept, recipient_ids=("a",)
        )
        self.assertEqual(
            (fb.decisions[0].status, fb.decisions[0].accepted_channel),
            ("accepted", "web"),
        )
        self.assertEqual(fallback_calls, [("a", "companion"), ("a", "web")])
        self.assertEqual(
            [(r.status, r.reason) for r in reentry_on_reject], [("failed", "reentrant")]
        )

        # BaseException mid-callback still resets reentry lock, keeps dedup, and starts cooldown.
        class SyntheticAbort(BaseException):
            pass

        abort_router = DeliveryRouter(
            recipients=(
                RecipientPolicy("a", channels=("companion", "web"), cooldown_s=20.0),
            ),
            default_cooldown_s=20.0,
        )
        e_abort = make_event("e-abort", created_mono=10.0, ttl_s=60.0)
        with self.assertRaises(SyntheticAbort):
            abort_router.dispatch(
                e_abort,
                now_mono=10.0,
                sender=lambda _req: (_ for _ in ()).throw(SyntheticAbort()),
            )
        self.assertEqual(
            abort_router.dispatch(
                e_abort, now_mono=11.0, sender=lambda _req: "accepted"
            )
            .decisions[0]
            .reason,
            "duplicate",
        )
        self.assertEqual(
            abort_router.dispatch(
                make_event("e-after-abort", created_mono=11.0),
                now_mono=11.0,
                sender=lambda _req: "accepted",
            )
            .decisions[0]
            .reason,
            "cooldown",
        )

        # Router remains usable after reentry attempts.
        after = router.dispatch(
            e2, now_mono=15.0, sender=lambda _req: "accepted", recipient_ids=("b",)
        )
        self.assertEqual(after.decisions[0].status, "accepted")

    def test_callback_errors_and_invalid_outcomes_fail_closed_per_recipient(
        self,
    ) -> None:
        calls: list[tuple[str, str]] = []

        def flaky_sender(req: DeliveryRequest) -> str:
            calls.append((req.recipient_id, req.channel))
            if req.recipient_id == "err":
                raise RuntimeError("synthetic transport failure")
            if req.recipient_id == "bad_ret":
                return "ok"  # invalid outcome label
            return "accepted"

        router = DeliveryRouter(
            recipients=(
                RecipientPolicy(
                    "err", channels=("companion", "messages", "web"), cooldown_s=30.0
                ),
                RecipientPolicy(
                    "bad_ret", channels=("companion", "web"), cooldown_s=30.0
                ),
                RecipientPolicy("ok_user", channels=("web",), cooldown_s=30.0),
            ),
            sender=flaky_sender,
        )

        res = router.dispatch(make_event("e-err", created_mono=10.0), now_mono=10.0)
        by_id = {d.recipient_id: d for d in res.decisions}
        self.assertEqual(
            (by_id["err"].status, by_id["err"].reason), ("uncertain", "callback_error")
        )
        self.assertEqual(
            (by_id["bad_ret"].status, by_id["bad_ret"].reason),
            ("uncertain", "invalid_outcome"),
        )
        self.assertEqual(
            (by_id["ok_user"].status, by_id["ok_user"].accepted_channel),
            ("accepted", "web"),
        )
        # No fallback attempted on err or bad_ret.
        self.assertEqual(
            calls, [("err", "companion"), ("bad_ret", "companion"), ("ok_user", "web")]
        )

        # Both err and bad_ret have cooldown active and e-err deduplicated.
        r_dup = router.dispatch(
            make_event("e-err", created_mono=10.0),
            now_mono=11.0,
            recipient_ids=("err", "bad_ret"),
        )
        self.assertEqual(
            [d.reason for d in r_dup.decisions], ["duplicate", "duplicate"]
        )
        r_cd = router.dispatch(
            make_event("e-next", created_mono=11.0),
            now_mono=11.0,
            recipient_ids=("err", "bad_ret"),
        )
        self.assertEqual([d.reason for d in r_cd.decisions], ["cooldown", "cooldown"])

    def test_malformed_inputs_fail_closed_without_allocating_state(self) -> None:
        calls: list[DeliveryRequest] = []
        router = DeliveryRouter(
            recipients=(RecipientPolicy("a", channels=("companion",)),),
            sender=lambda req: (calls.append(req), "accepted")[1],
            default_ttl_s=60.0,
            max_ttl_s=120.0,
            max_recipients=2,
        )

        bad_events: list[object] = [
            None,
            {"event_id": "x"},
            make_event(""),
            make_event("  "),
            make_event(" evt-1 "),
            make_event("bad\nid"),
            make_event("x" * 129),
            make_event("e1", kind="sleep"),
            make_event("e1", created_mono=float("nan")),
            make_event("e1", created_mono=float("inf")),
            make_event("e1", created_mono=-1.0),
            make_event("e1", created_mono=True),  # type: ignore[arg-type]
            make_event("e1", created_mono=10**400),
            make_event("e1", ttl_s=0.0),
            make_event("e1", ttl_s=-5.0),
            make_event("e1", ttl_s=121.0),
            make_event("e1", ttl_s=float("inf")),
            make_event("e1", ttl_s=False),  # type: ignore[arg-type]
        ]
        for bad in bad_events:
            res = router.dispatch(bad, now_mono=100.0)  # type: ignore[arg-type]
            self.assertEqual(
                (res.status, res.reason), ("failed", "malformed_event"), msg=repr(bad)
            )

        for bad_now in (float("nan"), float("inf"), -0.1, True, "100", 10**400):
            res = router.dispatch(make_event("e-valid"), now_mono=bad_now)  # type: ignore[arg-type]
            self.assertEqual(
                (res.status, res.reason),
                ("failed", "malformed_clock"),
                msg=repr(bad_now),
            )

        for bad_min in (-1, 1440, True, 12.5, "12:00"):
            res = router.dispatch(
                make_event("e-valid"), now_mono=100.0, local_minute=bad_min
            )  # type: ignore[arg-type]
            self.assertEqual(
                (res.status, res.reason),
                ("failed", "malformed_local_minute"),
                msg=repr(bad_min),
            )

        # Malformed sender.
        no_sender_router = DeliveryRouter(recipients=(RecipientPolicy("a"),))
        self.assertEqual(
            no_sender_router.dispatch(make_event("e1"), now_mono=100.0).reason,
            "malformed_sender",
        )
        self.assertEqual(
            router.dispatch(
                make_event("e1"), now_mono=100.0, sender="not-callable"
            ).reason,  # type: ignore[arg-type]
            "malformed_sender",
        )

        # Malformed recipient_ids (bare string, non-iterable, bad element, unbounded iterator).
        for bad_targets in ("a", 123, [" "], [123], itertools.repeat("a")):
            res = router.dispatch(
                make_event("e1"),
                now_mono=100.0,
                recipient_ids=bad_targets,  # type: ignore[arg-type]
            )
            self.assertEqual(
                (res.status, res.reason), ("failed", "malformed_recipients")
            )

        # Unknown recipient fails closed without allocating state.
        unk = router.dispatch(
            make_event("e1"), now_mono=100.0, recipient_ids=("ghost",)
        )
        self.assertEqual(
            (unk.status, unk.decisions[0].status, unk.decisions[0].reason),
            ("ok", "failed", "unknown_recipient"),
        )
        self.assertEqual(router.tracked_count(), 0)
        self.assertEqual(calls, [])

    def test_empty_channels_suppressed(self) -> None:
        calls: list[DeliveryRequest] = []
        router = DeliveryRouter(
            recipients=(RecipientPolicy("a", channels=()),),
            sender=lambda req: (calls.append(req), "accepted")[1],
        )
        res = router.dispatch(make_event("e1"), now_mono=100.0)
        self.assertEqual(
            (res.decisions[0].status, res.decisions[0].reason),
            ("suppressed", "no_channels"),
        )
        self.assertEqual(calls, [])

    def test_constructor_validation(self) -> None:
        with self.assertRaises(ValueError):
            DeliveryRouter(recipients=(RecipientPolicy("a", channels=("sms",)),))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            DeliveryRouter(recipients=(RecipientPolicy("a", channels=("web", "web")),))
        with self.assertRaises(TypeError):
            DeliveryRouter(recipients=(RecipientPolicy("a", channels=["web"]),))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            DeliveryRouter(recipients=(RecipientPolicy("a"), RecipientPolicy("a")))
        with self.assertRaises(ValueError):
            DeliveryRouter(
                recipients=(RecipientPolicy("a"), RecipientPolicy("b")),
                max_recipients=1,
            )
        with self.assertRaises(ValueError):
            DeliveryRouter(
                recipients=itertools.repeat(RecipientPolicy("a")), max_recipients=2
            )  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            DeliveryRouter(recipients=(RecipientPolicy("a", quiet_minutes=(600, 600)),))
        with self.assertRaises(ValueError):
            DeliveryRouter(recipients=(RecipientPolicy("a"),), max_seen_per_recipient=0)
        with self.assertRaises(ValueError):
            DeliveryRouter(
                recipients=(RecipientPolicy("a"),), default_ttl_s=500.0, max_ttl_s=100.0
            )
        with self.assertRaises(TypeError):
            DeliveryRouter(recipients=(RecipientPolicy("a"),), sender="bad")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
