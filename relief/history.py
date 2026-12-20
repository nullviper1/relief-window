"""Ordered transition receipts. The service signs decisions after authenticating each actor."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .contracts import Json, digest, encode

PREFIX = b"relief-window/v1/receipt/"
ZERO = "0" * 64


def sign(key: Ed25519PrivateKey, body: Json) -> Json:
    return {"body": body, "signature": key.sign(PREFIX + encode(body)).hex()}


def authenticate(envelope: Json, pin: str) -> Json:
    body = envelope["body"]
    if set(envelope) != {"body", "signature"} or not isinstance(body, dict):
        raise ValueError("invalid envelope")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin)).verify(
            bytes.fromhex(envelope["signature"]), PREFIX + encode(body)
        )
    except InvalidSignature as exc:
        raise ValueError("invalid signature") from exc
    return body


@dataclass
class Position:
    phase: str = "new"
    accepted: set[str] = field(default_factory=set)
    finished: set[str] = field(default_factory=set)
    escalated: set[str] = field(default_factory=set)
    sequence: int = 0
    previous: str = ZERO
    last: int = 0

    def advance(self, envelope: Json) -> None:
        body = envelope["body"]
        if (
            body["kind"] != "event"
            or body["sequence"] != self.sequence + 1
            or body["previous"] != self.previous
            or body["at"] < self.last
        ):
            raise ValueError("discontinuous stream")
        action = body["action"]
        if self.phase == "new" and action == "offer":
            self.phase = "offered"
        elif self.phase == "offered" and action == "accept" and body["actor"] not in self.accepted:
            self.accepted.add(body["actor"])
        elif self.phase == "offered" and action in {"decline", "withdraw", "invalidate", "commit"}:
            self.phase = action
        elif (
            self.phase == "commit"
            and action in {"finish", "escalate"}
            and body["details"]["case"] not in self.finished
        ):
            self.finished.add(body["details"]["case"])
            if action == "escalate":
                self.escalated.add(body["details"]["case"])
        else:
            raise ValueError("invalid event order")
        self.previous = digest(envelope)
        self.last = body["at"]
        self.sequence += 1


def replay(events: list[Json], pin: str, reference: str, head: str) -> Position:
    state = Position()
    for event in events:
        body = authenticate(event, pin)
        if body["reference"] != reference:
            raise ValueError("wrong handover")
        state.advance(event)
    if not events or state.previous != head:
        raise ValueError("missing history")
    return state


def history(db: sqlite3.Connection, ident: tuple[str, str, str]) -> list[Json]:
    return [
        json.loads(r["entry"])
        for r in db.execute(
            "SELECT entry FROM events WHERE tenant=? AND team=? AND reference=? ORDER BY revision",
            ident,
        )
    ]
