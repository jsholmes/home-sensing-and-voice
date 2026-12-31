# Agent instructions

For Jarvis work start with the [voice engineering handoff](JARVIS.md).

Read [README.md](README.md) before implementation. Start with [roadmap](docs/roadmap.md) and [architecture](docs/architecture.md). The [voice](docs/voice.md), [sensing](docs/sensing.md) and [hardware](docs/hardware.md) documents describe proposals. Verify actual implementation before assuming an interface exists.

## Architecture and ownership

- One monorepo, two independently runnable applications: `apps/voice` and `apps/sensing`.
- Use Python (uv, strict typing, Pydantic, asyncio, FastAPI, pytest) initially. Consider Rust for profiled ingestion bottlenecks, C/C++ with ESP-IDF for embedded firmware, and TypeScript/React for a future dashboard.
- Keep versioned shared contracts in `contracts/v1`. Synthetic fixtures and generic deployment examples may be shared.
- Use separate branches/worktrees for independent work. Coordinate schema changes. Build mock peers and keep the apps independently testable.

## Start a task

1. Read STATUS.md, VISION.md and ARCHITECTURE.md. Check current issues and open pull requests. Pick the highest priority unclaimed ready issue. Coordinate with its owner if work has started.
2. Claim it in a comment with scope and branch. Use a separate worktree from current main. Keep the issue open until acceptance checks pass. Flag any contract changes before modifying shared files.
3. Run make setup, make test and make demo-voice. Capture a synthetic failing case before a fix. Use offline doubles for external services. Keep live deployment and billable calls out of CI.
4. Open a PR referencing the issue. Include verification commands, outstanding risks and rollback. On merge check downstream dependencies and update ready or blocked labels. Hand off unfinished work with branch, commit, redacted evidence, next command and blocker.

Provide a reproducible setup, dependency lock, tests, configuration examples and rollback instructions. Report changes, commands, test outcomes and assumptions. Do not assume proposed interfaces or deliverables already exist.

## Privacy and safety

This repository is public. Commit only generic source, documentation and synthetic data. Do not commit household-specific configurations, locations, personal data, audio/video, CSI/radar recordings, credentials, tokens, floor plans, logs or identity embeddings. Use private local configuration and storage outside Git. Inspect staged changes for sensitive content before pushing. Ignore rules are not a substitute for review.

Keep sensor processing local by default, use consent and visible controls, and retain an unknown state when evidence is insufficient. The diary is not a medical or safety monitor. Do not infer permission to purchase, flash devices, activate recording or control real devices. Simulate actions first. Inferred identity is not authentication. Privileged commands require independent authorization.

## Review and delivery

Before staging a new Jarvis release, follow [Track and release a change](JARVIS.md#track-and-release-a-change). Require `make voice-release-check` on clean, current main. Reconcile issues, the board, private deployment evidence and the review checkout after each release. Keep an offline reviewer’s uncommitted work intact for review. A historical audit cannot approve a new release.

Keep the relevant guides and roadmap current as decisions change. Review the full diff for correctness, privacy and conflicts. Run applicable checks, resolve findings and merge reviewed project changes into main when required checks and repository rules permit. Verify main afterward. If blocked, report what remains open. Respect any explicit request for review only or a draft.
