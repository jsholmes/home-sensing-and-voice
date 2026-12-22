# 0001 · One platform, independent services

Accepted for the prototype. Voice and sensing share versioned interfaces and synthetic fixtures. Each must remain testable when the other is unavailable. Sensing reports observations with provenance and expiry. Voice owns response policy. Identity is a hint only.

Keep deployment data and operational incidents in a separate private repository. Secrets stay outside both repositories. Public tests must run without a network account. The current turn-based Wyoming implementation provides a baseline. Revisit transport and firmware after measuring latency and interruption with the same acoustic fixture.
