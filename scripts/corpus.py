"""Pinned CC BY 4.0 data. No source text or individual resolver data in reports."""

from __future__ import annotations

import csv
import hashlib
import io
import sqlite3
import zipfile
from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

from relief.contracts import Case, Responder, Snapshot, read

SHIFT = 8 * 3600
DAY = 86400


@dataclass(frozen=True, slots=True)
class Event:
    case: str
    at: int
    version: int
    state: str
    active: bool
    priority: int
    group: str | None
    owner: str | None

    @property
    def open(self) -> bool:
        return self.active and self.state not in {"Resolved", "Closed"}

    def task(self, window: int) -> Case:
        return Case(
            case=self.case,
            version=self.version,
            queue=self.group,
            prior=self.owner,
            priority=self.priority,
            due=window + (900, 1800, 3600, 7200)[self.priority - 1],
            tier=1,
            action="triage",
        )


def source(path: Path, fetch: bool) -> list[Event]:
    meta = read(Path("fixtures/source.json"))
    if fetch and not path.exists():
        blob = httpx.get(meta["url"], timeout=90, follow_redirects=True).raise_for_status().content
        if hashlib.sha256(blob).hexdigest() != meta["sha256"]:
            raise ValueError("archive changed")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
    raw = path.read_bytes()
    if len(raw) != meta["bytes"] or hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("source mismatch")

    def label(name: str) -> str | None:
        return None if name == "?" else name.lower().replace(" ", "-")

    result = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive, archive.open(meta["member"]) as f:
        for item in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")):
            at = int(
                datetime.strptime(item["sys_updated_at"], "%d/%m/%Y %H:%M")
                .replace(tzinfo=UTC)
                .timestamp()
            )
            result.append(
                Event(
                    item["number"].lower(),
                    at,
                    int(item["sys_mod_count"]),
                    item["incident_state"],
                    item["active"] == "true",
                    int(item["priority"][0]),
                    label(item["assignment_group"]),
                    label(item["assigned_to"]),
                )
            )
    return sorted(result, key=lambda r: (r.at, r.version, r.case))


def connect(events: list[Event]) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE updates(name TEXT,stamp INTEGER)")
    db.executemany("INSERT INTO updates VALUES(?,?)", ((e.case, e.at) for e in events))
    db.execute("CREATE INDEX instant ON updates(stamp)")
    return db


@dataclass
class Period:
    before: Snapshot
    after: Snapshot
    actual: set[str]
    visible: set[str]
    ambiguous: int


def shifts(events: list[Event], db: sqlite3.Connection) -> Iterator[Period]:
    # Estimating skill only from observed resolver assignments prior to the handoff.
    start = (events[0].at // SHIFT + 1) * SHIFT
    stop = events[-1].at
    history: deque[Event] = deque()
    point = 0
    for end in range(start, stop + 1, SHIFT):
        current: dict[str, Event] = {}
        while point < len(events) and events[point].at < end:
            row = events[point]
            current[row.case] = row
            history.append(row)
            point += 1
        while history and history[0].at < end - 28 * DAY:
            history.popleft()
        live = {k: v for k, v in current.items() if v.open}
        if not live:
            continue
        future = dict(live)
        pos = point
        while pos < len(events) and events[pos].at < end + 900:
            r = events[pos]
            if r.case in live:
                future[r.case] = r
            pos += 1
        truth = {
            row[0]
            for row in db.execute(
                "SELECT DISTINCT name FROM updates WHERE stamp>=? AND stamp<?", (end, end + 900)
            )
        } & live.keys()
        visible = {
            k
            for k, a in live.items()
            if (a.state, a.owner, a.group, a.priority, a.active)
            != (
                future[k].state,
                future[k].owner,
                future[k].group,
                future[k].priority,
                future[k].active,
            )
        }
        groups: dict[str, set[str]] = defaultdict(set)
        recent: dict[str, int] = {}
        for e in history:
            if e.owner and e.group and e.at < end - SHIFT:
                groups[e.owner].add(e.group)
                recent[e.owner] = e.at
        roster = [
            Responder(
                actor=a,
                clearance=1,
                valid_until=end + 7200,
                queues=sorted(groups[a]),
                free=list(range(8)),
            )
            for a in sorted(groups, key=lambda a: (-recent[a], a))[:24]
        ]
        # Chunk only oversized windows. No interpretation as a single staffing pool across chunks.
        for offset in range(0, len(live), 512):
            keys = sorted(live)[offset : offset + 512]

            def view(
                rows: dict[str, Event],
                when: int,
                ids: list[str] = keys,
                team: list[Responder] = roster,
                window: int = end,
            ) -> Snapshot:
                return Snapshot(
                    schema_version="1",
                    team="desk",
                    window=window,
                    complete=True,
                    captured=when,
                    cases=[rows[k].task(window) for k in ids if rows[k].open],
                    responders=team,
                )

            yield Period(
                view(live, end - 1),
                view(future, end + 899),
                set(truth) & set(keys),
                visible & set(keys),
                sum(k in truth and future[k].version <= live[k].version for k in keys),
            )
