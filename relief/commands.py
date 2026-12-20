"""Offline operator review, calendar exchange and stakeholder verification."""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from .adapters import build, calendar, stamp
from .contracts import SLOT, Json, Snapshot, read
from .engine import RULES, plan, recheck
from .history import authenticate, replay
from .migrations import upgrade
from .report import dump, render, sarif


def configure(commands: argparse._SubParsersAction[Any]) -> None:
    commands.add_parser("schema")
    p = commands.add_parser(
        "collect", help="normalize a protected CSV export and UTC free/busy projection"
    )
    for arg in ("roster", "cases", "busy"):
        p.add_argument(arg, type=Path)
    for name in ("plan", "compare"):
        p = commands.add_parser(name)
        p.add_argument("snapshot", type=Path)
        p.add_argument("--at", type=int, help="historical replay only")
        if name == "plan":
            p.add_argument("--out", required=True, type=Path)
        else:
            p.add_argument("fresh", type=Path)
    p = commands.add_parser("upgrade")
    p.add_argument("db", type=Path)
    p.add_argument("backup", type=Path)
    for name in ("replay", "verify"):
        p = commands.add_parser(name)
        p.add_argument("file", type=Path)
        p.add_argument("pin")
        if name == "replay":
            p.add_argument("reference")
            p.add_argument("head")


def export(result: Json, now: int, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=False, mode=0o700)
    proof = result["shortage"]
    work = result["assignments"]
    rows = [
        ("Recommendation", result["decision"].upper()),
        ("Shift start UTC", stamp(result["window"])),
        ("Risk", str(result["risk"])),
        ("Tentative reviews", str(len(work))),
        ("Unplaced", str(proof["missing"])),
        ("Snapshot digest", result["reference"]),
    ]
    rows.extend((rule, RULES[rule]) for rule in result["rules"])
    if proof["missing"]:
        slots = proof["slots"]
        rows.append(
            (
                "Capacity proof",
                f"{len(proof['cases'])} cases share {len(slots)} eligible intervals. Short by {proof['missing']}.",
            )
        )
        rows.append(("Cases competing", ", ".join(proof["cases"])))
        rows.extend(
            ("Eligible slot", f"{a['actor']} at {stamp(result['window'] + a['index'] * SLOT)}")
            for a in slots
        )
    rows.extend((a["case"], a["why"].replace("_", " ")) for a in result["unplaced"])
    rows.extend(
        (stamp(a["start"]), f"{a['case']} / {a['actor']} / {a['action']} / due {stamp(a['due'])}")
        for a in work
    )
    rows.append(
        (
            "Decision boundary",
            "Preview only. Obtain signed acceptance and a fresh ticket readback before transfer.",
        )
    )
    files = {
        "review.html": render("Relief Window", rows),
        "schedule.json": dump(result),
        "schedule.sarif": dump(sarif("relief-window", [result], RULES)),
    }
    for name, text in files.items():
        (out / name).write_bytes((text + "\n").encode())
    if result["decision"] == "ready":
        for number, actor in enumerate(sorted({r["actor"] for r in work}), 1):
            individual = [a for a in work if a["actor"] == actor]
            (out / f"tentative-{number:03d}.ics").write_bytes(
                calendar(individual, now, result["reference"])
            )


def execute(args: argparse.Namespace) -> None:
    match args.op:
        case "schema":
            print(dump(Snapshot.model_json_schema()))
        case "upgrade":
            print(upgrade(args.db, args.backup))
        case "collect":
            print(dump(build(args.roster, args.cases, args.busy).model_dump()))
        case "verify":
            data = read(args.file)
            print(dump(authenticate(data.get("summary", data), args.pin)))
        case "replay":
            state = replay(read(args.file)["events"], args.pin, args.reference, args.head)
            print(
                dump(
                    dict(
                        phase=state.phase,
                        events=state.sequence,
                        accepted=len(state.accepted),
                        completed=len(state.finished - state.escalated),
                        escalated=len(state.escalated),
                        head=state.previous,
                    )
                )
            )
        case "plan" | "compare":
            now = int(time.time()) if args.at is None else args.at
            s = Snapshot.model_validate(read(args.snapshot))
            if args.op == "plan":
                result = plan(s, now)
                result.update(historical=args.at is not None, evaluated=now)
                export(result, now, args.out)
            else:
                result = recheck(s, Snapshot.model_validate(read(args.fresh)), now)
            print(dump(result))
            if result["decision"] != "ready":
                raise SystemExit(1)
        case _:
            raise ValueError("unknown command")


def sample(now: int, team: str = "staff") -> Json:
    window = (now // SLOT + 2) * SLOT

    def task(name: str, queue: str, tier: int) -> Json:
        return dict(
            case=name,
            version=6,
            priority=1,
            queue=queue,
            prior="old-watch",
            due=window + SLOT,
            tier=tier,
            action="validation",
        )

    def person(name: str, skills: list[str], level: int) -> Json:
        return dict(
            actor=name, clearance=level, valid_until=window + 8 * SLOT, free=[0], queues=skills
        )

    return dict(
        schema_version="1",
        team=team,
        window=window,
        complete=True,
        captured=now,
        cases=[task("inc-104", "cloud", 1), task("inc-108", "identity", 2)],
        responders=[person("avery", ["cloud", "identity"], 2), person("sam", ["cloud"], 1)],
    )


def demo() -> None:
    now = 1800000000
    original = sample(now)
    staffed = plan(Snapshot.model_validate(original), now)
    original["responders"][1]["free"] = []
    short = plan(Snapshot.model_validate(original), now)
    print(
        dump(
            dict(
                ready={r["case"]: r["actor"] for r in staffed["assignments"]},
                after_calendar_change=short["decision"],
                rules=short["rules"],
                shortage=short["shortage"],
            )
        )
    )
