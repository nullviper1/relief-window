"""Calendar interoperability, capacity certificates, case churn and contract checks."""

import json
from contextlib import closing
from itertools import product
from pathlib import Path

import pytest
from icalendar import Calendar
from pydantic import ValidationError

from relief.adapters import Roster, build, freebusy, tickets
from relief.commands import export, sample
from relief.contracts import Json, Snapshot, read
from relief.engine import eligibility, match, plan, recheck, shortage
from scripts.corpus import Event, connect, shifts, source
from scripts.evaluate import evaluate, flow
from scripts.verify import classify

FIX = Path("fixtures")
NOW = 1800000000
CONTROLS = json.loads((FIX / "benchmark_data.json").read_bytes())


@pytest.mark.parametrize("case", CONTROLS, ids=[c["name"] for c in CONTROLS])
def test_control(case: Json) -> None:
    assert classify(case["record"]) == case["expected"]


def test_preview(tmp_path: Path) -> None:
    s = build(FIX / "roster.json", FIX / "cases.csv", FIX / "freebusy.ics")
    assert s == Snapshot.model_validate(sample(NOW, "support"))
    result = plan(s, NOW)
    assert result["decision"] == "ready" and flow(s) == len(result["assignments"]) == 2
    assert result["assignments"][0]["actor"] == "sam"
    folder = tmp_path / "new"
    export(result, NOW, folder)
    invites = list(folder.glob("*.ics"))
    assert len(invites) == 2
    for p in invites:
        raw = p.read_bytes()
        assert b"inc-" not in raw and b"avery" not in raw and b"sam" not in raw
        event = Calendar.from_ical(raw).walk("VEVENT")[0]
        assert str(event["STATUS"]) == "TENTATIVE"
        assert int(event.decoded("DTSTART").timestamp()) == s.window
        assert int(event.decoded("DTEND").timestamp()) == s.window + 900
    with pytest.raises(FileExistsError):
        export(result, NOW, folder)
    export(plan(s, NOW + 300), NOW + 300, tmp_path / "held")
    assert not list((tmp_path / "held").glob("*.ics"))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("T080000Z", "T075500Z"),
        ("T080000Z", "T080001Z"),
        ("T083000Z", "T083001Z"),
        ("DTEND:20270115T103000Z", "DTEND:20270115T102959Z"),
        ("X-RELIEF-ACTOR:sam", "X-RELIEF-ACTOR:avery"),
        ("UID:sam", "UID:avery"),
        ("FREEBUSY:", "FREEBUSY;FBTYPE=FREE:"),
        ("T084500Z", "T104500Z"),
        ("VERSION:2.0", "VERSION:1.0"),
        ("Z/2027", "/2027"),
        ("END:VFREEBUSY", "END:VEVENT"),
    ],
)
def test_reject_unproven_calendar(before: str, after: str) -> None:
    roster = Roster.model_validate(read(FIX / "roster.json"))
    with pytest.raises(ValueError):
        freebusy((FIX / "freebusy.ics").read_text().replace(before, after), roster)


def test_overlap_one_second(tmp_path: Path) -> None:
    p = tmp_path / "busy.ics"
    p.write_text((FIX / "freebusy.ics").read_text().replace("T084500Z", "T084459Z", 1))
    s = build(FIX / "roster.json", FIX / "cases.csv", p)
    assert s.responders[0].free == [] and s.responders[1].free == [0]
    assert plan(s, NOW)["rules"] == ["R1"]


@pytest.mark.parametrize(
    "before,after",
    [
        ("number", "note"),
        ("inc-104", "INC 104"),
        (",6,", ",6.5,"),
        ("084500Z", "084500"),
        ("validation", "validation,extra"),
    ],
)
def test_csv_rejected(before: str, after: str) -> None:
    with pytest.raises(ValueError):
        tickets((FIX / "cases.csv").read_text().replace(before, after))


def test_all_small_graphs() -> None:
    seats = [(0, "one"), (0, "two"), (1, "two")]
    for bits in range(512):
        graph = {
            str(i): [seat for j, seat in enumerate(seats) if bits & (1 << (3 * i + j))]
            for i in range(3)
        }
        allocation = match(graph)
        best = max(
            tuple(s is not None for s in a)
            for a in product(*[[None, *choices] for choices in graph.values()])
            if len({s for s in a if s is not None}) == sum(s is not None for s in a)
        )
        assert tuple(k in allocation for k in graph) == best
        witness = shortage(graph, allocation)
        neighbors = {s for k in witness["cases"] for s in graph[k]}
        assert len(witness["cases"]) - len(neighbors) == witness["missing"] == 3 - len(allocation)
        assert {(s["index"], s["actor"]) for s in witness["slots"]} == neighbors
    with pytest.raises(ValueError):
        shortage({"case": [seats[0]]}, {})


def test_limit_and_unknowns() -> None:
    raw = sample(NOW)
    raw["cases"] = [dict(raw["cases"][0], case=f"a{i}") for i in range(512)]
    snapshot = Snapshot.model_validate(raw)
    assert len(eligibility(snapshot)) == 512
    assert plan(snapshot, NOW)["shortage"]["missing"] == 510
    raw["cases"].append(dict(raw["cases"][0], case="b"))
    with pytest.raises(ValidationError):
        Snapshot.model_validate(raw)
    raw = sample(NOW)
    raw["complete"] = False
    raw["cases"][0]["queue"] = None
    assert plan(Snapshot.model_validate(raw), NOW)["risk"] == 100


def test_clock_and_digest() -> None:
    old = Snapshot.model_validate(sample(NOW))
    raw = sample(NOW)
    raw["cases"].reverse()
    raw["responders"][0]["queues"].reverse()
    fresh = Snapshot.model_validate(dict(raw, captured=NOW + 1))
    assert old.pin() == fresh.pin()
    assert plan(old, NOW + 299)["decision"] == "ready"
    assert plan(old, NOW + 300)["rules"] == ["R4"]
    assert recheck(old, fresh, NOW + 90)["decision"] == "ready"
    assert recheck(old, fresh, NOW + 91)["rules"] == ["R4"]
    raw["cases"][1]["case"] = "another"
    changes = recheck(old, Snapshot.model_validate(dict(raw, captured=NOW + 1)), NOW + 1)
    assert changes["changed_cases"] == ["another", "inc-104"] and changes["rules"] == ["R3"]
    raw["responders"][1]["free"] = []
    assert recheck(
        Snapshot.model_validate(raw), Snapshot.model_validate(dict(raw, captured=NOW + 1)), NOW + 1
    )["rules"] == ["R2"]


def test_shift_edges_and_corpus_pin(tmp_path: Path) -> None:
    p = tmp_path / "input"
    p.write_bytes(b"test")
    with pytest.raises(ValueError, match="source mismatch"):
        source(p, False)

    def row(case: str, offset: int, version: int = 1) -> Event:
        return Event(case, NOW + offset, version, "New", True, 1, "id", "old")

    events = [row("a", -60), row("b", -30), row("a", 0, 2), row("b", 900, 2)]
    with closing(connect(events)) as db:
        period = next(shifts(events, db))
    assert period.actual == {"a"} and not period.visible
    observed = evaluate(period)
    assert observed["revision"]["tp"] == 1 and observed["visible"]["fn"] == 1
