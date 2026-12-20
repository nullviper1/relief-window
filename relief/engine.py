"""Prefix-optimal matching and a checkable shortage witness, without external solvers."""

from __future__ import annotations

from collections import deque

from .contracts import SLOT, Case, Json, Snapshot

type Seat = tuple[int, str]
type Graph = dict[str, list[Seat]]
type Allocation = dict[str, Seat]
RULES = {
    "R1": "No eligible responder can finish before the deadline",
    "R2": "The eligible slots cannot cover all competing cases",
    "R3": "The case set, roster or approval changed",
    "R4": "The handover or evidence window has expired",
    "R5": "Required coverage evidence is missing or incomplete",
}
WEIGHTS = {"R1": 65, "R2": 55, "R3": 70, "R4": 60, "R5": 85}


def summary(flags: set[str]) -> Json:
    return {
        "rules": sorted(flags),
        "weights": {r: WEIGHTS[r] for r in sorted(flags)},
        "risk": min(100, sum(WEIGHTS[r] for r in flags)),
        "decision": "hold" if flags else "ready",
    }


def order(c: Case) -> tuple[int, int, str]:
    return c.due or 0, c.priority, c.case


def eligibility(s: Snapshot) -> Graph:
    slots = sorted((i, r.actor, r) for r in s.responders for i in r.free or [])
    graph: Graph = {}
    for c in sorted(s.cases, key=order):
        edges: list[Seat] = []
        if c.due and c.queue and c.tier:
            for i, actor, r in slots:
                finish = s.window + (i + 1) * SLOT
                if finish > c.due:
                    break
                if (
                    actor != c.prior
                    and r.valid_until is not None
                    and r.valid_until >= finish
                    and r.clearance is not None
                    and r.clearance >= c.tier
                    and c.queue in (r.queues or [])
                ):
                    edges.append((i, actor))
        graph[c.case] = edges
    return graph


def match(graph: Graph) -> Allocation:
    """Augment in deadline order. Never evict a previously covered case."""
    assignment: Allocation = {}
    occupant: dict[Seat, str] = {}
    for root in graph:
        pending = deque([root])
        visited = {root}
        path: dict[Seat, str] = {}
        available = None
        while pending and available is None:
            case = pending.popleft()
            for seat in graph[case]:
                if seat in path:
                    continue
                path[seat] = case
                if seat not in occupant:
                    available = seat
                    break
                other = occupant[seat]
                if other not in visited:
                    visited.add(other)
                    pending.append(other)
        while available is not None:
            case = path[available]
            previous = assignment.get(case)
            occupant[available] = case
            assignment[case] = available
            available = previous
    return assignment


def shortage(graph: Graph, matched: Allocation) -> Json:
    """Alternating reachability supplies S with |S| minus |neighbors(S)| equal to the deficit."""
    reverse = {seat: case for case, seat in matched.items()}
    cases = set(graph) - matched.keys()
    queue = deque(cases)
    choices: set[Seat] = set()
    while queue:
        case = queue.popleft()
        for seat in graph[case]:
            if seat not in reverse:
                raise ValueError("assignment has an augmenting path")
            choices.add(seat)
            other = reverse[seat]
            if other not in cases:
                cases.add(other)
                queue.append(other)
    return {
        "cases": sorted(cases),
        "slots": [{"index": i, "actor": a} for i, a in sorted(choices)],
        "missing": len(cases) - len(choices),
    }


def diagnostics(s: Snapshot, c: Case) -> str:
    if c.due is None or c.queue is None or c.tier is None:
        return "missing_case_fields"
    if c.due < s.window + SLOT:
        return "deadline_before_first_finish"
    skilled = [r for r in s.responders if c.queue in (r.queues or []) and r.actor != c.prior]
    if not skilled:
        return "no_successor_for_queue"
    qualified = [r for r in skilled if r.clearance and r.clearance >= c.tier]
    if not qualified:
        return "insufficient_clearance"
    return "no_free_slot_before_expiry"


def plan(s: Snapshot, now: int) -> Json:
    flags: set[str] = set()
    if not s.complete or not s.cases or not s.responders:
        flags.add("R5")
    if not (0 <= now - s.captured < 300 and now < s.window <= now + 3600):
        flags.add("R4")
    incomplete = [
        r.actor for r in s.responders if None in (r.valid_until, r.clearance, r.free, r.queues)
    ]
    if incomplete or any(None in (c.queue, c.due, c.tier) for c in s.cases):
        flags.add("R5")
    graph = eligibility(s)
    assigned = match(graph)
    work = []
    gaps = []
    for c in sorted(s.cases, key=order):
        if c.case in assigned:
            i, actor = assigned[c.case]
            work.append(
                {
                    "case": c.case,
                    "version": c.version,
                    "actor": actor,
                    "action": c.action,
                    "start": s.window + i * SLOT,
                    "finish": s.window + (i + 1) * SLOT,
                    "due": c.due,
                }
            )
        elif graph[c.case]:
            flags.add("R2")
            gaps.append({"case": c.case, "why": "competing_for_same_slots"})
        else:
            flags.add("R1")
            gaps.append({"case": c.case, "why": diagnostics(s, c)})
    return {
        "schema_version": "1",
        "reference": s.pin(),
        "window": s.window,
        **summary(flags),
        "assignments": work,
        "unplaced": gaps,
        "incomplete_roster": sorted(incomplete),
        "shortage": shortage(graph, assigned),
    }


def changes(old: Snapshot, new: Snapshot) -> list[str]:
    prior = {c.case: c for c in old.cases}
    latest = {c.case: c for c in new.cases}
    return sorted(key for key in prior.keys() | latest.keys() if prior.get(key) != latest.get(key))


def recheck(old: Snapshot, new: Snapshot, now: int) -> Json:
    changed = changes(old, new)
    flags: set[str] = set()
    if old.pin() != new.pin():
        flags.add("R3")
    if not (old.captured < new.captured <= now < new.captured + 90 and now < old.window):
        flags.add("R4")
    # A fresh copy of an infeasible schedule cannot become a positive recommendation.
    flags.update(plan(new, now)["rules"])
    return {**summary(flags), "reference": old.pin(), "changed_cases": changed}
