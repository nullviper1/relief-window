"""Canonical contracts for a single team and one two-hour review window."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

SLOT = 900
HORIZON = 8
type Json = dict[str, Any]
Name = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Stamp = Annotated[int, Field(gt=0, le=253402300799)]
Tier = Annotated[int, Field(ge=1, le=3)]
Index = Annotated[int, Field(ge=0, lt=HORIZON)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


def encode(data: object) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data: object) -> str:
    return hashlib.sha256(encode(data)).hexdigest()


def unique(fields: list[tuple[str, Any]]) -> Json:
    if len(fields) != len(dict(fields)):
        raise ValueError("duplicate field")
    return dict(fields)


def read(path: Path) -> Json:
    with path.open("rb") as f:
        raw = f.read(4194305)
    if len(raw) > 4194304:
        raise ValueError("document too large")
    value = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("object required")
    return value


class Case(Model):
    case: Name
    version: Annotated[int, Field(ge=0, le=2**31 - 1)]
    priority: Annotated[int, Field(ge=1, le=4)]
    queue: Name | None
    prior: Name | None
    due: Stamp | None
    tier: Tier | None
    action: Literal["triage", "containment", "validation", "communication", "escalation"]


class Responder(Model):
    actor: Name
    clearance: Tier | None
    valid_until: Stamp | None
    queues: list[Name] | None = Field(max_length=128)
    free: list[Index] | None = Field(max_length=HORIZON)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        for collection in [self.queues, self.free]:
            if collection is not None and len(collection) != len(set(collection)):
                raise ValueError("duplicate slot or skill")
        return self


class Snapshot(Model):
    schema_version: Literal["1"]
    team: Name
    window: Stamp
    captured: Stamp
    complete: bool
    cases: list[Case] = Field(max_length=512)
    responders: list[Responder] = Field(max_length=96)

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.window % SLOT or self.window + HORIZON * SLOT > 253402300799:
            raise ValueError("invalid review window")
        if len({r.actor for r in self.responders}) != len(self.responders) or len(
            {r.case for r in self.cases}
        ) != len(self.cases):
            raise ValueError("ambiguous case or actor")
        return self

    def material(self) -> Json:
        data = self.model_dump(exclude={"captured"})
        data["cases"].sort(key=lambda c: c["case"])
        data["responders"].sort(key=lambda r: r["actor"])
        for who in data["responders"]:
            for field in ("queues", "free"):
                if who[field] is not None:
                    who[field].sort()
        return data

    def pin(self) -> str:
        return digest(self.material())
