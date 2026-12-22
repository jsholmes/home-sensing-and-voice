"""Synthetic joint demo. Both components run against an explicit, frozen UTC time."""

import asyncio
from datetime import datetime

from apps.sensing.replay import at
from apps.sensing.service import serve
from apps.voice.diary import answer
from apps.voice.facts import lookup_fact


async def main() -> None:
    for stamp in ("10:11:30", "10:35:00", "10:39:00", "10:47:00"):
        now = at(stamp)

        def frozen(stamp: datetime = now) -> datetime:
            return stamp

        async with serve(now) as port:
            print(
                stamp,
                await answer(port, authorized=True, private=True, clock=frozen),
            )
    print("Shared speaker", await answer(port, authorized=True))
    print("Offline", await answer(port, authorized=True, private=True))
    fact = lookup_fact(
        {"demo": {"t": now.timestamp(), "v": 70}},
        {"kind": "temperature", "room": "demo"},
        now=now.timestamp(),
    )
    print("Independent voice fact", fact.value, fact.units)


if __name__ == "__main__":
    asyncio.run(main())
