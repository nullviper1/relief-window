"""Signed offers and all-or-nothing ownership, serialized with the proof exchange."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .contracts import Digest, Json, Model, Name, Snapshot, digest, encode
from .engine import plan, recheck, summary
from .history import Position, history, replay, sign

ROLES = {"admin", "lead", "analyst", "duty", "reader"}
RIGHTS = {
    "offer": {"lead"},
    "mine": {"analyst"},
    "accept": {"analyst"},
    "decline": {"analyst"},
    "withdraw": {"lead", "admin"},
    "commit": {"duty"},
    "finish": {"analyst"},
    "escalate": {"admin"},
    "review": {"lead", "duty", "admin"},
    "timeline": {"lead", "duty", "admin"},
    "metrics": {"lead", "duty", "admin"},
    "brief": ROLES,
    "reconcile": {"admin"},
}


class Pointer(Model):
    reference: Digest


class Consent(Pointer):
    assignment: Digest


class Commit(Pointer):
    current: Snapshot


class Evidence(Pointer):
    case: Name
    proof: Digest


class Reconciliation(Model):
    proof: Digest


def reset_after_restore(db: sqlite3.Connection) -> None:
    # Old streams stay signed by the old pin. The new generation may never advance them.
    db.execute("INSERT OR REPLACE INTO recovery SELECT DISTINCT tenant,team,1,NULL FROM windows")


def hold(reason: str, ref: str = "", rule: str = "R3") -> Json:
    return {**summary({rule}), "reason": reason, "reference": ref}


def active(db: sqlite3.Connection, scope: tuple[str, str], role: str) -> set[str]:
    return {
        r["actor"]
        for r in db.execute(
            "SELECT actor FROM identities WHERE tenant=? AND audience=? AND role=? AND active=1",
            (*scope, role),
        )
    }


def metrics(
    db: sqlite3.Connection, scope: tuple[str, str], data: Json, now: int, recovering: bool
) -> Json:
    Model.model_validate(data)
    counts = db.execute(
        """SELECT count(*) AS pending, coalesce(sum(start+900<=?),0) AS late
      FROM bookings WHERE tenant=? AND team=?""",
        (now, *scope),
    ).fetchone()
    return {
        "decision": "ok",
        "pending_reviews": counts["pending"],
        "overdue_slots": counts["late"],
        "recovery_required": recovering,
    }


def commit(
    db: sqlite3.Connection,
    scope: tuple[str, str],
    ref: str,
    now: int,
    state: str,
    pos: Position,
    packet: Snapshot,
    request: Commit,
    tasks: list[Json],
    required: set[str],
    eligible: set[str],
    leader: str,
    record: Callable[..., Json],
) -> Json:
    ident = (*scope, ref)
    if state != "offered":
        return hold("offer_not_live", ref)
    if required != pos.accepted:
        return hold("waiting_for_consent", ref, "R5")
    if leader not in active(db, scope, "lead") or required - eligible:
        return hold("authority_revoked", ref)
    current = request.current
    evaluation = recheck(packet, current, now)
    if evaluation["decision"] != "ready" or current.captured <= pos.last:
        if current.captured <= pos.last or "R4" in evaluation["rules"]:
            return hold("readback_required", ref, "R4")
        entry = record(
            "invalidate", snapshot=current.pin(), changed=len(evaluation["changed_cases"])
        )
        return {**entry, **evaluation, "reference": ref, "reason": "refresh_and_reoffer"}
    for task in tasks:
        if db.execute(
            """SELECT 1 FROM bookings WHERE tenant=? AND
            ((actor=? AND start=?) OR item=?)""",
            (scope[0], task["actor"], task["start"], task["case"]),
        ).fetchone():
            return hold("reservation_conflict", ref, "R2")
    db.executemany(
        "INSERT INTO bookings(tenant,team,reference,actor,item,start,window) VALUES(?,?,?,?,?,?,?)",
        [(*ident, t["actor"], t["case"], t["start"], packet.window) for t in tasks],
    )
    return record("commit", snapshot=current.pin(), captured=current.captured, count=len(tasks))


def close_case(
    db: sqlite3.Connection,
    scope: tuple[str, str],
    ref: str,
    now: int,
    who: str,
    op: str,
    pos: Position,
    pending: list[Json],
    request: Evidence,
    record: Callable[..., Json],
) -> Json:
    ident = (*scope, ref)
    item = next((a for a in pending if a["case"] == request.case), None)
    if pos.phase != "commit" or not item or (who != item["actor"] and op != "escalate"):
        return {"decision": "refused"}
    if op == "finish" and now < item["start"]:
        return hold("review_not_started", ref, "R4")
    if not db.execute(
        "DELETE FROM bookings WHERE tenant=? AND team=? AND reference=? AND item=?",
        (*ident, request.case),
    ).rowcount:
        return hold("missing_booking", ref, "R5")
    return record(op, case=request.case, proof=request.proof, late=now > item["finish"])


def dispatch(
    db: sqlite3.Connection,
    user: sqlite3.Row,
    op: str,
    data: Json,
    now: int,
    key: Ed25519PrivateKey,
    generation: str,
) -> Json:
    who = user["actor"]
    scope = (user["tenant"], user["audience"])
    if user["role"] not in RIGHTS.get(op, set()):
        return {"decision": "refused"}
    recovering = bool(
        db.execute(
            "SELECT 1 FROM recovery WHERE tenant=? AND team=? AND restored=1", scope
        ).fetchone()
    )
    if op == "reconcile":
        proof = Reconciliation.model_validate(data).proof
        if not recovering:
            return hold("no_recovery")
        db.execute(
            "UPDATE recovery SET restored=0, proof=? WHERE tenant=? AND team=?", (proof, *scope)
        )
        db.execute("DELETE FROM bookings WHERE tenant=? AND team=?", scope)
        return {"decision": "reconciled", "reference": proof}
    if recovering and op not in {"timeline", "metrics"}:
        return hold("recovery_required")
    if op == "metrics":
        return metrics(db, scope, data, now, recovering)
    pos = Position()
    if op == "offer":
        packet = Snapshot.model_validate(data)
        if packet.team != scope[1]:
            return {"decision": "refused"}
        report = plan(packet, now)
        if report["decision"] != "ready":
            return report
        if not {a["actor"] for a in report["assignments"]} <= active(db, scope, "analyst"):
            return hold("unknown_analyst", packet.pin(), "R5")
        ref = digest([generation, *scope, who, packet.captured, packet.pin(), digest(report)])
        ident = (*scope, ref)
        if (
            db.execute(
                "INSERT OR IGNORE INTO windows VALUES(?,?,?,?,?,?,?)",
                (*ident, generation, encode(data), encode(report), who),
            ).rowcount
            != 1
        ):
            return hold("already_offered", ref)
        leader = who
        events: list[Json] = []
    else:
        request: Pointer
        if op in {"accept", "decline"}:
            request = Consent.model_validate(data)
        elif op == "commit":
            request = Commit.model_validate(data)
        elif op in {"finish", "escalate"}:
            request = Evidence.model_validate(data)
        else:
            request = Pointer.model_validate(data)
        ref = request.reference
        ident = (*scope, ref)
        row = db.execute(
            "SELECT * FROM windows WHERE tenant=? AND team=? AND reference=?", ident
        ).fetchone()
        if not row:
            return {"decision": "refused"}
        events = history(db, ident)
        saved = db.execute(
            "SELECT head FROM checkpoints WHERE tenant=? AND team=? AND reference=?", ident
        ).fetchone()
        if row["generation"] != generation or not saved:
            if op == "timeline" and user["role"] == "admin":
                return {"decision": "ok", "reference": ref, "archived": True, "events": events}
            return hold("archived_generation", ref)
        packet = Snapshot.model_validate_json(row["packet"])
        report = json.loads(row["report"])
        leader = row["leader"]
        if (
            digest([generation, *scope, leader, packet.captured, packet.pin(), digest(report)])
            != ref
            or not events
        ):
            return hold("invalid_snapshot", ref, "R5")
        pos = replay(events, key.public_key().public_bytes_raw().hex(), ref, saved["head"])

    def record(action: str, **details: Any) -> Json:
        signed = sign(
            key,
            dict(
                kind="event",
                schema_version="1",
                generation=generation,
                tenant=scope[0],
                team=scope[1],
                actor=who,
                at=now,
                sequence=pos.sequence + 1,
                previous=pos.previous,
                reference=ref,
                action=action,
                details=details,
            ),
        )
        pos.advance(signed)
        db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (*ident, pos.sequence, encode(signed)))
        db.execute("INSERT OR REPLACE INTO checkpoints VALUES(?,?,?,?)", (*ident, pos.previous))
        return {"decision": action, "reference": ref, "receipt": signed, "head": pos.previous}

    tasks: list[Json] = report["assignments"]
    required = {t["actor"] for t in tasks}
    eligible = active(db, scope, "analyst")
    pending = [a for a in tasks if a["case"] not in pos.finished]
    if op == "offer":
        return record("offer", snapshot=packet.pin(), schedule=digest(tasks), count=len(tasks))
    if op == "timeline":
        return {"decision": "ok", "reference": ref, "events": events, "head": pos.previous}
    state = pos.phase
    if state == "offered" and now >= packet.window:
        state = "expired"
    if state == "commit" and not pending:
        state = "escalated" if pos.escalated else "closed"
    if op == "brief":
        # Fixed allowlist. No case handles, notes, assignments or responder names.
        body = dict(
            kind="summary",
            schema_version="1",
            at=now,
            phase=state,
            count=len(tasks),
            accepted=len(pos.accepted),
            required=len(required),
            completed=len(pos.finished - pos.escalated),
            escalated=len(pos.escalated),
            overdue=sum(a["finish"] <= now for a in pending) if pos.phase == "commit" else 0,
            unavailable=sum(a["actor"] not in eligible for a in pending),
        )
        return {"decision": "ok", "summary": sign(key, body)}
    if op == "review":
        return {
            "decision": "ok",
            "reference": ref,
            "phase": state,
            "snapshot": packet.model_dump(),
            "report": report,
            "waiting": sorted(required - pos.accepted),
            "unavailable": sorted(required - eligible),
            "pending": pending,
            "head": pos.previous,
        }
    if op == "withdraw":
        if pos.phase != "offered" or (who != leader and user["role"] != "admin"):
            return hold("not_withdrawable", ref)
        return record("withdraw")
    if op == "commit" and isinstance(request, Commit):
        return commit(
            db,
            scope,
            ref,
            now,
            state,
            pos,
            packet,
            request,
            tasks,
            required,
            eligible,
            leader,
            record,
        )
    if op in {"finish", "escalate"} and isinstance(request, Evidence):
        return close_case(db, scope, ref, now, who, op, pos, pending, request, record)
    mine = [a for a in tasks if a["actor"] == who]
    if not mine:
        return {"decision": "refused"}
    assignment = digest([ref, who, mine])
    if op == "mine":
        return {
            "decision": "ok",
            "reference": ref,
            "phase": state,
            "tasks": mine,
            "assignment": assignment,
            "accepted": who in pos.accepted,
        }
    if op in {"accept", "decline"} and isinstance(request, Consent):
        if state != "offered" or request.assignment != assignment:
            return hold("invalid_or_expired_assignment", ref)
        if op == "accept" and who in pos.accepted:
            return hold("already_accepted", ref)
        return record(op, assignment=assignment)
    return {"decision": "refused"}
