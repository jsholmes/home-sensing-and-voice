"""Synthetic end-to-end exercises. No transport or sensor is involved."""

import unittest

from apps.sensing.behavior.delivery import (
    DeliveryRequest,
    DeliveryRouter,
    EstimateEvent,
    RecipientPolicy,
)
from apps.sensing.behavior.transitions import TransitionDetector


class EstimateRoutingTest(unittest.TestCase):
    def test_routes_require_explicit_consent(self):
        router = DeliveryRouter((RecipientPolicy("new"),))
        result = router.dispatch(
            EstimateEvent("event", "nap", 1.0),
            now_mono=1.0,
            sender=lambda _: "accepted",
        )
        self.assertEqual(result.decisions[0].reason, "no_channels")

    def test_sample_to_individual_fallback_and_silent_recovery(self):
        # One person uses a fallback. The other has muted this view.
        detector = TransitionDetector()
        router = DeliveryRouter(
            (
                RecipientPolicy("a", channels=("companion", "web", "messages")),
                RecipientPolicy("b", channels=("web",), opted_out=True),
            ),
            default_cooldown_s=10,
            default_ttl_s=20,
        )
        calls = []

        def mock(request: DeliveryRequest) -> str:
            calls.append((request.recipient_id, request.event.kind, request.channel))
            return "rejected" if request.channel == "companion" else "accepted"

        seq = 0
        for count, eyes, quality in (
            (31, "open", "ok"),
            (122, "closed", "ok"),
            (15, "open", "ok"),
            (1, "open", "frozen"),
            (50, "open", "ok"),
            (121, "closed", "ok"),
            (31, "open", "ok"),
        ):
            for _ in range(count):
                seq += 1
                signal = detector.observe(
                    at=seq,
                    epoch=1,
                    seq=seq,
                    quality=quality,
                    present=True,
                    eyes=eyes,
                    moving=False,
                )
                if signal.event is None:
                    continue
                event = EstimateEvent(str(seq), signal.event, seq)
                result = router.dispatch(event, now_mono=seq, sender=mock)
                self.assertEqual(result.decisions[0].accepted_channel, "web")
                self.assertEqual(result.decisions[1].reason, "opted_out")
                replay = router.dispatch(event, now_mono=seq, sender=mock)
                self.assertTrue(all(d.reason == "duplicate" for d in replay.decisions))

        self.assertEqual(
            calls,
            [
                ("a", kind, channel)
                for kind in ("nap", "nap", "wake")
                for channel in ("companion", "web")
            ],
        )
