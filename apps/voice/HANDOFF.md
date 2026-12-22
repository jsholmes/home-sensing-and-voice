# Mock delegation

The household assistant and a personal agent have separate authority. [This simulation](handoff.py) models both ends inside one process. No service listens or sends messages. No provider, contacts, private memories or actual tasks are involved.

Run `.venv/bin/python -m unittest discover -s apps/voice -p test_handoff.py -v` after setup. Regenerate the [wire schema](../../contracts/v1/handoff.schema.json) with `.venv/bin/python apps/voice/handoff.py`.

1. A trusted caller supplies fresh, independently authenticated [private access](RECALL.md). The simulator creates a 60-second local ticket scoped to the site, user, generated ID and exact scenario. Only version, opaque ID and scenario cross the mock boundary. No raw text or authority flag is allowed.
2. The available scenarios are a music suggestion and two fixed messages to an imaginary recipient. A message requires a separate positive confirmation bound to the specific request. Only the trusted operator can approve. An inferred voice has no such authority.
3. Submission acknowledges acceptance. A timeout leaves status uncertain. Query by the same ID and retry that request. Never create a second message to compensate for a lost acknowledgement.
4. The worker can mark an accepted ticket simulated once by recording its ID. Cancellation and expiry prevent this. A late cancellation reports prior completion. Terminal responses are stable on retries.

The in-memory ledger lasts for one experiment. Restart invalidates all tickets. This is a protocol test and provides no durable delivery guarantee. Before real use, independently authenticate both ends, persist idempotency records, display the exact destination and contents for confirmation, bind that approval to immutable content and expiry, and enforce revocation at execution. No external connector is part of this phase.
