"""Closed v1 vocabulary for anonymous synthetic replays. No media or identity fields."""

import json
from datetime import timedelta
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    model_validator,
)

TTL = timedelta(seconds=10)
Room = Literal["a", "b"]
Signal = Literal[
    "awake",
    "possible_onset",
    "sleep",
    "transfer_start",
    "transfer_end",
    "matched",
    "outage",
    "empty",
    "ambiguous",
]
State = Literal["unknown", "awake", "likely_asleep"]


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, allow_inf_nan=False
    )


class Header(Strict):
    version: Literal[1] = Field(alias="schema")
    site: Literal["demo"]


class Observation(Header):
    type: Literal["observation"]
    source: Literal["sim1", "sim2"]
    session: Literal["s1", "s2"]
    seq: int = Field(ge=1)
    room: Room
    kind: Signal
    at: AwareDatetime
    received: AwareDatetime

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.at > self.received:
            raise ValueError("received before observation")
        return self


class Gap(Strict):
    start: AwareDatetime
    end: AwareDatetime


class Snapshot(Header):
    as_of: AwareDatetime
    last_observed: AwareDatetime | None
    expires_at: AwareDatetime | None

    @model_validator(mode="after")
    def clock(self) -> Self:
        stamp = self.last_observed
        if self.expires_at != (stamp + TTL if stamp else None) or (
            stamp and stamp > self.as_of
        ):
            raise ValueError("inconsistent observation time or expiry")
        return self

    def fresh(self) -> bool:
        return self.expires_at is not None and self.as_of < self.expires_at


Occupancy = Literal["unknown", "occupied", "empty"]
Quality = Literal["usable", "missing", "expired", "outage", "uncertain"]


class Context(Snapshot):
    type: Literal["occupancy"]
    room: Room
    source: Literal["sim1", "sim2"] | None
    occupancy: Occupancy
    quality: Quality

    @model_validator(mode="after")
    def usable(self) -> Self:
        if self.occupancy != "unknown":
            if self.quality != "usable" or not self.fresh() or not self.source:
                raise ValueError("occupancy needs current evidence")
        elif self.quality == "usable":
            raise ValueError("unknown occupancy has no usable evidence")
        return self


class Diary(Snapshot):
    type: Literal["diary"]
    revision: int = Field(ge=0)
    state: State
    onset_earliest: AwareDatetime | None
    onset_latest: AwareDatetime | None
    continuity: Literal["unknown", "observed", "inferred"]
    gaps: tuple[Gap, ...]
    provisional: Literal[True] = True
    confidence: None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.state != "unknown" and not self.fresh():
            raise ValueError("stale observations require unknown state")
        start, end = self.onset_earliest, self.onset_latest
        if self.state != "likely_asleep":
            if start or end or self.gaps or self.continuity != "unknown":
                raise ValueError("no active interval")
            return self
        if (
            not start
            or not end
            or not self.last_observed
            or not start <= end <= self.last_observed
        ):
            raise ValueError("missing or reversed bounds")
        if self.continuity != ("inferred" if self.gaps else "observed"):
            raise ValueError("inconsistent continuity")
        for gap in self.gaps:
            if not end <= gap.start < gap.end <= self.last_observed:
                raise ValueError("gap outside active interval")
            end = gap.end
        return self


SCHEMA: TypeAdapter[Observation | Context | Diary] = TypeAdapter(
    Annotated[Observation | Context | Diary, Field(discriminator="type")]
)

if __name__ == "__main__":
    print(json.dumps(SCHEMA.json_schema(), indent=2, sort_keys=True))
