"""Move real signed commands through the ASGI service, including competing reservations."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from relief.adapters import build
from relief.commands import sample
from relief.contracts import Json, digest
from relief.history import authenticate, replay
from relief.service import Service, make_app, open_db, provision
from tests import test_service
from tests.test_service import Session

session = test_service.session


@pytest.fixture
def desk(session: Session) -> Session:
    for actor in ("lead", "duty", "reader", "avery", "sam"):
        session.enroll(actor, "analyst" if actor in ("avery", "sam") else actor)
    return session


def call(s: Session, who: str, op: str, /, status: int = 200, **kw: Any) -> Json:
    return s.post("call", s.authorize(op, kw, actor=who), status)


def offer(s: Session, *, accept: bool = True) -> tuple[str, Json]:
    folder = Path("fixtures")
    data = build(folder / "roster.json", folder / "cases.csv", folder / "freebusy.ics").model_dump()
    data.update(team="staff", captured=s.clock.now)
    result = call(s, "lead", "offer", **data)
    assert result["decision"] == "offer"
    ref = result["reference"]
    if accept:
        for who in ("avery", "sam"):
            work = call(s, who, "mine", reference=ref)
            assert len(work["tasks"]) == 1 and work["tasks"][0]["actor"] == who
            assert (
                call(s, who, "accept", reference=ref, assignment=work["assignment"])["decision"]
                == "accept"
            )
    refresh(s, data)
    return ref, data


def refresh(s: Session, data: Json) -> None:
    s.clock.now += 1
    data["captured"] = s.clock.now


def book(s: Session, ref: str, data: Json) -> Json:
    return call(s, "duty", "commit", reference=ref, current=data)


def test_close_and_verify(desk: Session) -> None:
    s = desk
    ref, data = offer(s)
    assert book(s, ref, data)["decision"] == "commit"
    proof = digest("verified ticket revision")
    evidence: Json = dict(reference=ref, case="inc-108", proof=proof)
    call(s, "sam", "finish", status=403, **evidence)
    assert call(s, "avery", "finish", **evidence)["reason"] == "review_not_started"
    s.clock.now = data["window"]
    assert call(s, "avery", "finish", **evidence)["decision"] == "finish"
    call(s, "avery", "finish", status=403, **evidence)
    s.clock.now += 901
    assert call(s, "lead", "metrics")["overdue_slots"] == 1
    r = call(s, "sam", "finish", reference=ref, case="inc-104", proof=digest(2))
    assert r["receipt"]["body"]["details"]["late"]
    assert call(s, "duty", "metrics")["pending_reviews"] == 0
    summary = call(s, "reader", "brief", reference=ref)["summary"]
    pin = s.store.signer.public_key().public_bytes_raw().hex()
    assert authenticate(summary, pin)["phase"] == "closed"
    assert not any(
        x in str(summary) for x in ["inc-", "avery", "sam", "staff", ref, "old-watch", proof]
    )
    events = call(s, "duty", "timeline", reference=ref)["events"]
    position = replay(events, pin, ref, r["head"])
    assert len(position.finished) == 2 and position.sequence == 6
    for bad in (events[:-1], events[::-1], events[1:], events + [events[-1]]):
        with pytest.raises(ValueError):
            replay(bad, pin, ref, r["head"])
    with pytest.raises(ValueError):
        replay(events, pin, "a" * 64, r["head"])
    events[0]["body"]["actor"] = "other"
    with pytest.raises(ValueError):
        replay(events, pin, ref, r["head"])
    with pytest.raises(ValueError):
        authenticate(summary, "0" * 64)


@pytest.mark.parametrize("drift", ["version", "calendar", "prior", "removed", "new", "incomplete"])
def test_cannot_reuse_invalidated_offer(desk: Session, drift: str) -> None:
    ref, data = offer(desk)
    current = deepcopy(data)
    match drift:
        case "version":
            current["cases"][0]["version"] += 1
        case "calendar":
            current["responders"][0]["free"] = []
        case "prior":
            current["cases"][0]["prior"] = "new-owner"
        case "removed":
            current["cases"].pop()
        case "new":
            current["cases"].append(dict(current["cases"][0], case="new"))
        case "incomplete":
            current["complete"] = False
    result = book(desk, ref, current)
    assert result["decision"] == "hold" and "R3" in result["rules"]
    assert result["reference"] == ref and result["receipt"]["body"]["action"] == "invalidate"
    assert book(desk, ref, data)["reason"] == "offer_not_live"
    assert call(desk, "lead", "metrics")["pending_reviews"] == 0


def test_acknowledgement_and_decline(desk: Session) -> None:
    s = desk
    ref, data = offer(s, accept=False)
    assert book(s, ref, data)["reason"] == "waiting_for_consent"
    assert call(s, "duty", "review", reference=ref)["waiting"] == ["avery", "sam"]
    assignment = call(s, "avery", "mine", reference=ref)["assignment"]
    assert call(s, "sam", "accept", reference=ref, assignment=assignment)["decision"] == "hold"
    assert call(s, "avery", "accept", reference=ref, assignment=assignment)["decision"] == "accept"
    assert call(s, "avery", "accept", reference=ref, assignment=assignment)["decision"] == "hold"
    assert (
        call(s, "avery", "decline", reference=ref, assignment=assignment)["decision"] == "decline"
    )
    assert book(s, ref, data)["reason"] == "offer_not_live"
    ref, data = offer(s)
    assert call(s, "lead", "withdraw", reference=ref)["decision"] == "withdraw"
    assert book(s, ref, data)["reason"] == "offer_not_live"


def test_fresh_readback_after_final_acceptance(desk: Session) -> None:
    ref, data = offer(desk, accept=False)
    for actor in ("avery", "sam"):
        work = call(desk, actor, "mine", reference=ref)
        call(desk, actor, "accept", reference=ref, assignment=work["assignment"])
    assert book(desk, ref, data)["reason"] == "readback_required"
    desk.clock.now += 90
    assert book(desk, ref, data)["reason"] == "readback_required"
    refresh(desk, data)
    assert book(desk, ref, data)["decision"] == "commit"


def test_expiry(desk: Session) -> None:
    ref, data = offer(desk)
    desk.clock.now = data["window"]
    assert book(desk, ref, data)["reason"] == "offer_not_live"
    assert call(desk, "reader", "brief", reference=ref)["summary"]["body"]["phase"] == "expired"


@pytest.mark.parametrize("victim", ["avery", "lead"])
def test_revocation_at_commit(desk: Session, victim: str) -> None:
    ref, data = offer(desk)
    pending = desk.authorize("commit", {"reference": ref, "current": data}, actor="duty")
    assert call(desk, "ops", "revoke", actor=victim)["decision"] == "revoked"
    assert desk.post("call", pending)["reason"] == "authority_revoked"
    desk.post("call", pending, 403)


def test_escalations_are_not_completions(desk: Session) -> None:
    ref, data = offer(desk)
    assert book(desk, ref, data)["decision"] == "commit"
    call(desk, "ops", "revoke", actor="sam")
    assert call(desk, "reader", "brief", reference=ref)["summary"]["body"]["unavailable"] == 1
    for c in data["cases"]:
        assert (
            call(desk, "ops", "escalate", reference=ref, case=c["case"], proof=digest(c))[
                "decision"
            ]
            == "escalate"
        )
    result = call(desk, "reader", "brief", reference=ref)["summary"]["body"]
    assert result["phase"] == "escalated" and result["completed"] == 0 and result["escalated"] == 2


def test_concurrent_handover_serialization(desk: Session) -> None:
    first, data = offer(desk)
    second, other = offer(desk)
    tokens = [
        desk.authorize("commit", {"reference": r, "current": p}, actor="duty")
        for r, p in [(first, data), (second, other)] * 2
    ]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda t: desk.post("call", t), tokens))
    assert sorted(r.get("reason", r["decision"]) for r in results) == [
        "commit",
        "offer_not_live",
        "reservation_conflict",
        "reservation_conflict",
    ]
    assert call(desk, "duty", "metrics")["pending_reviews"] == 2


def test_role_and_audience(desk: Session) -> None:
    raw = sample(desk.clock.now)
    assert call(desk, "lead", "offer", **dict(raw, complete=False))["rules"] == ["R5"]
    invalid: Json = dict(raw, notes="redacted")
    assert call(desk, "lead", "offer", **invalid)["risk"] == 85
    call(desk, "lead", "offer", status=403, **dict(raw, team="different"))
    raw["responders"][1]["actor"] = "unknown"
    assert call(desk, "lead", "offer", **raw)["reason"] == "unknown_analyst"
    ref, data = offer(desk)
    for op in ("timeline", "review", "mine", "withdraw"):
        call(desk, "reader", op, status=403, reference=ref)
    call(desk, "lead", "commit", status=403, reference=ref, current=data)
    desk.enroll("other", "reader", "south")
    desk.post(
        "call", desk.authorize("brief", {"reference": ref}, actor="other", tenant="south"), 403
    )


def test_restore_requires_manual_reconciliation(desk: Session) -> None:
    ref, data = offer(desk)
    result = book(desk, ref, data)
    backup = desk.root / "cold"
    backup.touch()
    with closing(open_db(desk.store.path)) as db, closing(open_db(backup)) as copy:
        db.backup(copy)
    new = desk.root / "recovered"
    provision(new, backup)
    store = Service(new, desk.clock)
    with TestClient(make_app(store)) as api:
        s = Session(api, desk.clock, store, desk.root)
        s.enroll("recovery")
        assert call(s, "recovery", "metrics")["recovery_required"]
        assert call(s, "recovery", "brief", reference=ref)["reason"] == "recovery_required"
        archived = call(s, "recovery", "timeline", reference=ref)
        assert archived["archived"]
        assert (
            replay(
                archived["events"],
                desk.store.signer.public_key().public_bytes_raw().hex(),
                ref,
                result["head"],
            ).phase
            == "commit"
        )
        assert call(s, "recovery", "reconcile", proof=digest(data))["decision"] == "reconciled"
        assert call(s, "recovery", "metrics")["pending_reviews"] == 0
        assert call(s, "recovery", "review", reference=ref)["reason"] == "archived_generation"
        assert call(s, "recovery", "reconcile", proof=digest(data))["decision"] == "hold"
