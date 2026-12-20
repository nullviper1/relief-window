"""Bounded ServiceNow CSV and UTC VFREEBUSY exchange for a protected workstation."""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import Field

from .contracts import (
    HORIZON,
    SLOT,
    Case,
    Json,
    Model,
    Name,
    Responder,
    Snapshot,
    Stamp,
    Tier,
    digest,
    read,
)

HEADER = [
    "number",
    "sys_mod_count",
    "priority",
    "assignment_group",
    "assigned_to",
    "due_date",
    "u_clearance",
    "u_next_action",
]


class Profile(Model):
    actor: Name
    queues: list[Name] = Field(min_length=1, max_length=128)
    clearance: Tier
    valid_until: Stamp
    shift_start: Stamp
    shift_end: Stamp


class Roster(Model):
    team: Name
    window: Stamp
    captured: Stamp
    complete: bool
    people: list[Profile] = Field(min_length=1, max_length=96)


def text_file(path: Path) -> str:
    with path.open("rb") as f:
        raw = f.read(4194305)
    if len(raw) > 4194304 or b"\x00" in raw:
        raise ValueError("invalid input")
    return raw.decode("utf-8-sig")


def timestamp(value: str) -> int:
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", value):
        raise ValueError("expected UTC second precision")
    return int(datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp())


def stamp(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y%m%dT%H%M%SZ")


def tickets(raw: str) -> list[Case]:
    rows = csv.reader(io.StringIO(raw, newline=""), strict=True)
    if next(rows, None) != HEADER:
        raise ValueError("expected approved export columns")
    result: list[Case] = []
    for row in rows:
        if len(row) != len(HEADER) or len(result) >= 512:
            raise ValueError("row or case count")
        key, version, priority, group, owner, due, tier, action = row
        if not version.isdecimal() or not priority.isdecimal():
            raise ValueError("integer revision and priority required")
        result.append(
            Case.model_validate(
                dict(
                    case=key,
                    version=int(version),
                    priority=int(priority),
                    queue=group or None,
                    prior=owner or None,
                    due=timestamp(due) if due else None,
                    tier=int(tier) if tier else None,
                    action=action,
                )
            )
        )
    return result


def freebusy(raw: str, roster: Roster) -> dict[str, list[tuple[int, int]]]:
    lines = re.sub(r"\r?\n[ \t]", "", raw).splitlines()
    if not lines or lines[0] != "BEGIN:VCALENDAR" or lines[-1] != "END:VCALENDAR":
        raise ValueError("calendar required")
    result: dict[str, list[tuple[int, int]]] = {}
    seen = set()
    calendar: dict[str, str] = {}
    entry: dict[str, str] | None = None
    required = {"UID", "DTSTAMP", "DTSTART", "DTEND", "X-RELIEF-ACTOR"}
    intervals: list[tuple[int, int]] = []
    for line in lines[1:-1]:
        if line == "BEGIN:VFREEBUSY" and entry is None:
            entry = {}
            intervals = []
            continue
        if line == "END:VFREEBUSY" and entry is not None:
            if set(entry) != required:
                raise ValueError("missing component fields")
            actor = entry["X-RELIEF-ACTOR"]
            uid = entry["UID"]
            issued = timestamp(entry["DTSTAMP"])
            if (
                not uid
                or uid in seen
                or actor in result
                or not 0 <= roster.captured - issued < 300
                or timestamp(entry["DTSTART"]) > roster.window
                or timestamp(entry["DTEND"]) < roster.window + HORIZON * SLOT
            ):
                raise ValueError("calendar incomplete or stale")
            seen.add(uid)
            result[actor] = intervals
            entry = None
            continue
        field, sep, value = line.partition(":")
        if not sep:
            raise ValueError("invalid content line")
        if entry is None:
            if field not in ("VERSION", "PRODID") or field in calendar:
                raise ValueError("unsupported calendar property")
            calendar[field] = value
        elif field in (
            "FREEBUSY",
            "FREEBUSY;FBTYPE=BUSY",
            "FREEBUSY;FBTYPE=BUSY-UNAVAILABLE",
            "FREEBUSY;FBTYPE=BUSY-TENTATIVE",
        ):
            for period in value.split(","):
                begin, end = map(timestamp, period.split("/"))
                if begin >= end or len(intervals) >= 128:
                    raise ValueError("invalid busy period")
                intervals.append((begin, end))
        elif field not in required or field in entry:
            raise ValueError("unsupported component property")
        else:
            entry[field] = value
    if (
        entry is not None
        or calendar.get("VERSION") != "2.0"
        or not calendar.get("PRODID")
        or result.keys() != {p.actor for p in roster.people}
    ):
        raise ValueError("incomplete roster")
    return result


def build(roster_file: Path, case_file: Path, busy: Path) -> Snapshot:
    roster = Roster.model_validate(read(roster_file))
    blocks = freebusy(text_file(busy), roster)
    people = []
    for r in roster.people:
        free = []
        for i in range(HORIZON):
            start = roster.window + i * SLOT
            end = start + SLOT
            if (
                r.shift_start <= start
                and end <= r.shift_end
                and not any(a < end and start < b for a, b in blocks[r.actor])
            ):
                free.append(i)
        if r.shift_start >= r.shift_end:
            raise ValueError("invalid shift")
        people.append(
            Responder(
                actor=r.actor,
                clearance=r.clearance,
                valid_until=r.valid_until,
                queues=r.queues,
                free=free,
            )
        )
    return Snapshot(
        schema_version="1",
        team=roster.team,
        window=roster.window,
        captured=roster.captured,
        complete=roster.complete,
        cases=tickets(text_file(case_file)),
        responders=people,
    )


def calendar(work: list[Json], at: int, reference: str) -> bytes:
    """Local, tentative, non-identifying reminders. Never send an invitation."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Relief Window//Review slots 1//EN"]
    for row in work:
        uid = digest([reference, row])[:40]
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}@relief.invalid",
                f"DTSTAMP:{stamp(at)}",
                f"DTSTART:{stamp(row['start'])}",
                f"DTEND:{stamp(row['finish'])}",
                "SUMMARY:Restricted case review",
                "CLASS:PRIVATE",
                "STATUS:TENTATIVE",
                "END:VEVENT",
            ]
        )
    return ("\r\n".join([*lines, "END:VCALENDAR", ""])).encode("ascii")
