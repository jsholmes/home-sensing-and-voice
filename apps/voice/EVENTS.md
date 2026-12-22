# Previewing event policy

Run `.venv/bin/python apps/voice/events.py` after setup. The first line shows the disabled default for an urgent incident. The remaining lines show a fixed synthetic replay. Each log entry has only a simulated elapsed second, a numeric incident and a decision code. Nothing is queued for later delivery.

| Simulated input | Decision in the explicit dry run |
|---|---|
| Informational event | Consider for a future digest |
| Normal event | Mark for review |
| From 22:00 through 06:59 local time | Suppress informational and normal events |
| Urgent event | Mark as priority even during quiet hours. Never deliver |
| Equal or lower urgency for the same incident | Suppress the duplicate |
| Increased urgency before acknowledgement | Evaluate the higher level once |
| Acknowledged incident | Suppress all further occurrences, including escalations |
| At least 15 minutes old | Expire, regardless of retries |
| Reused ID with a different topic or creation time | Reject the conflict |

Quiet hours and expiry are example settings. The caller supplies a local minute for quiet hours and a separate monotonic second for ordering and expiry. Moving a wall clock cannot revive an event. Each replay lasts at most one simulated day. Incident numbers are unique within the replay. Unknown acknowledgements do nothing. Only two made-up topics are accepted.

The [implementation](events.py) has no live source, message payloads, recipient, delivery adapter, schedule, worker or persisted state. `dry_run=True` only enables in-memory decisions. The [tests](test_events.py) check the import list, run the example with Python audit hooks denying file, socket and process operations, and exercise boundary cases. These are regression checks on the current code. Any future delivery design needs independent review, explicit consent, trusted acknowledgements, per-person quiet settings, privacy and stop controls. Do not depend on this demo for alerts.

End the process to discard the log. Revert these files to remove the experiment. No bridge or device settings change.
