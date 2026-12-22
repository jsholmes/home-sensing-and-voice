"""In-process task handoff simulator. No network, contact lookup or real effects."""

import asyncio
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

if __package__:
    from .recall import Access, Scope
else:
    from recall import Access, Scope

Action = Literal["suggest_music", "send_delay", "send_arrival"]
State = Literal["prepared", "approved", "accepted", "cancelled", "expired", "simulated"]


class Envelope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    version: Literal[1] = 1
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    action: Action


class Acknowledgement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    version: Literal[1] = 1
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    state: State


def schema() -> str:
    return (
        json.dumps(TypeAdapter(Envelope | Acknowledgement).json_schema(), indent=2)
        + "\n"
    )


@dataclass
class _Ticket:
    scope: Scope
    request: Envelope
    expires: float
    state: State = "prepared"


class MockPeer:
    """A single event loop owns the private authorization and simulation ledger."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._tickets: dict[str, _Ticket] = {}
        self.ack_ready = asyncio.Event()
        self.ack_ready.set()
        self.simulations: list[str] = []

    def prepare(self, access: Access, action: Action) -> Envelope:
        scope = access.scope()
        if scope is None:
            raise PermissionError("private authenticated session required")
        request = Envelope(id=secrets.token_hex(16), action=action)
        self._tickets[request.id] = _Ticket(scope, request, self._clock() + 60)
        return request

    def _ticket(self, request: Envelope) -> _Ticket:
        ticket = self._tickets.get(request.id)
        if ticket is None or ticket.request != request:
            raise PermissionError("unrecognized handoff")
        if (
            ticket.state in ("prepared", "approved", "accepted")
            and self._clock() >= ticket.expires
        ):
            ticket.state = "expired"
        return ticket

    def _owned(self, access: Access, request: Envelope) -> _Ticket:
        ticket = self._ticket(request)
        if ticket.scope != access.scope():
            raise PermissionError("unrecognized handoff")
        return ticket

    def approve(
        self, access: Access, request: Envelope, *, confirmed: bool = False
    ) -> None:
        """Only the trusted operator can supply a positive confirmation."""
        ticket = self._owned(access, request)
        if confirmed is not True or ticket.state != "prepared":
            raise PermissionError("fresh confirmation required")
        ticket.state = "approved"

    async def submit(
        self, access: Access, request: Envelope, *, timeout: float = 1
    ) -> Acknowledgement:
        ticket = self._owned(access, request)
        if ticket.state == "prepared" and request.action != "suggest_music":
            raise PermissionError("outbound request needs approval")
        if ticket.state in ("prepared", "approved"):
            ticket.state = "accepted"
        # Simulate a delayed or lost ack after admission. A retry reuses the ID.
        async with asyncio.timeout(timeout):
            await self.ack_ready.wait()
        return Acknowledgement(id=request.id, state=self.status(access, request))

    def status(self, access: Access, request: Envelope) -> State:
        return self._owned(access, request).state

    def cancel(self, access: Access, request: Envelope) -> State:
        ticket = self._owned(access, request)
        if ticket.state in ("prepared", "approved", "accepted"):
            ticket.state = "cancelled"
        return ticket.state

    def complete(self, request: Envelope) -> State:
        """Mock worker. The only simulated effect is appending one opaque ID."""
        ticket = self._ticket(request)
        if ticket.state == "accepted":
            self.simulations.append(request.id)
            ticket.state = "simulated"
        return ticket.state


if __name__ == "__main__":
    print(schema(), end="")
