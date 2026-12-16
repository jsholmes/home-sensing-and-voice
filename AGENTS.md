# Agent instructions

Read [README.md](README.md) before implementation. It is the project's design and roadmap; proposed interfaces are not yet implemented.

## Architecture and ownership

- One monorepo, two independently runnable applications: `apps/voice` and `apps/sensing`.
- Use Python (uv, strict typing, Pydantic, asyncio, FastAPI, pytest) initially; consider Rust for profiled ingestion bottlenecks, C/C++ with ESP-IDF for embedded firmware, and TypeScript/React for a future dashboard.
- Keep versioned shared contracts in `contracts/v1`; synthetic fixtures and generic deployment examples may be shared.
- Use separate branches/worktrees for independent work. Coordinate schema changes; build mock peers and keep the apps independently testable.

## First milestones

1. Sensing: synthetic nap/transfer/outage replay, versioned event schema, timeline and read-only API; add `make demo-sensing`.
2. Voice: text-driven simulator for overlapping wake events, exactly one response/action, ambiguous or unavailable context; add `make demo-voice`.
3. Joint demo: read-only diary query across the two apps, including when sensing is unavailable. Verify each application survives the other's outage.
4. Add live device adapters only after offline tests pass. Measure incremental sensor value using the same replay intervals.

Provide a reproducible setup, dependency lock, tests, configuration examples and rollback instructions. Report changes, commands, test outcomes and assumptions. Do not assume proposed interfaces or deliverables already exist.

## Privacy and safety

This repository is public. Commit only generic source, documentation and synthetic data. Do not commit household-specific configurations, locations, personal data, audio/video, CSI/radar recordings, credentials, tokens, floor plans, logs or identity embeddings. Use private local configuration and storage outside Git. Inspect staged changes for sensitive content before pushing; ignore rules are not a substitute for review.

Keep sensor processing local by default, use consent and visible controls, and retain an unknown state when evidence is insufficient. The diary is not a medical or safety monitor. Do not infer permission to purchase, flash devices, activate recording or control real devices. Simulate actions first. Inferred identity is not authentication; privileged commands require independent authorization.
