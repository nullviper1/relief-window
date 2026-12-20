"""Replay historical updates and audit maximum cardinality with independent network flow."""

from __future__ import annotations

import argparse
import platform
import statistics
import sys
import time
from collections import Counter
from contextlib import closing
from math import ceil
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import networkx as nx  # type: ignore[import-untyped]

from relief.contracts import Json, Snapshot, read
from relief.engine import Graph, changes, eligibility, plan
from relief.report import dump
from scripts.corpus import Period, connect, shifts, source


def flow(s: Snapshot) -> int:
    # Separate graph construction and networkx preflow-push provide the reference count.
    net = nx.DiGraph()
    net.add_nodes_from(("start", "finish"))
    for r in s.responders:
        for block in r.free or []:
            net.add_edge((r.actor, block), "finish", capacity=1)
    for task in s.cases:
        name = "case/" + task.case
        net.add_edge("start", name, capacity=1)
        for person in s.responders:
            if (
                person.actor == task.prior
                or not task.queue
                or task.queue not in (person.queues or [])
                or not task.tier
                or (person.clearance or 0) < task.tier
            ):
                continue
            bound = min(task.due or 0, person.valid_until or 0)
            for block in person.free or []:
                if s.window + (block + 1) * 900 <= bound:
                    net.add_edge(name, (person.actor, block), capacity=1)
    return int(
        nx.maximum_flow_value(net, "start", "finish", flow_func=nx.algorithms.flow.preflow_push)
    )


def greedy(graph: Graph, scarce: bool) -> int:
    occupied = set()
    load: Counter[str] = Counter()
    # Urgent first or fewest remaining eligible choices first. Stable alphabetical tie break.
    remaining = list(graph)
    while remaining:
        if scarce:
            k = min(remaining, key=lambda item: sum(seat not in occupied for seat in graph[item]))
        else:
            k = remaining[0]
        remaining.remove(k)
        free = [slot for slot in graph[k] if slot not in occupied]
        if free:
            best = min(free, key=lambda v: (load[v[1]], v[0], v[1]))
            occupied.add(best)
            load[best[1]] += 1
    return len(occupied)


def evaluate(p: Period) -> Json:
    s = p.before
    ids = {c.case for c in s.cases}
    detected = set(changes(s, p.after))
    begin = time.perf_counter_ns()
    result = plan(s, s.window - 1)
    elapsed = time.perf_counter_ns() - begin
    accepted = result["assignments"]
    graph = eligibility(s)
    slots = {(a["actor"], a["start"]) for a in accepted}
    if len(slots) != len(accepted) or len({a["case"] for a in accepted}) != len(accepted):
        raise ValueError("double booking")
    if any(((a["start"] - s.window) // 900, a["actor"]) not in graph[a["case"]] for a in accepted):
        raise ValueError("forbidden slot")
    optimal = flow(s)
    proof = result["shortage"]
    reachable = {edge for k in proof["cases"] for edge in graph[k]}
    if (
        optimal != len(accepted)
        or proof["missing"] != len(ids) - optimal
        or reachable != {(seat["index"], seat["actor"]) for seat in proof["slots"]}
        or len(proof["cases"]) - len(reachable) != proof["missing"]
    ):
        raise ValueError("invalid capacity certificate")

    def confusion(pred: set[str]) -> dict[str, int]:
        return dict(
            tp=len(pred & p.actual),
            fp=len(pred - p.actual),
            fn=len(p.actual - pred),
            tn=len(ids - (pred | p.actual)),
        )

    return dict(
        window=s.window,
        decisions=len(ids),
        missing_group=sum(c.queue is None for c in s.cases),
        unassigned=sum(c.prior is None for c in s.cases),
        ambiguous=p.ambiguous,
        exact=optimal,
        most_capacity=greedy(graph, False),
        scarcity_first=greedy(graph, True),
        ready=int(result["decision"] == "ready"),
        revision=confusion(detected),
        visible=confusion(p.visible),
        ns=elapsed,
    )


def aggregate(rows: list[Json]) -> Json:
    times = sorted(r["ns"] / 1e6 for r in rows)
    result: Json = dict(
        batches=len(rows),
        boundaries=len({r["window"] for r in rows}),
        p50_ms=round(statistics.median(times), 4),
        p95_ms=round(times[ceil(0.95 * len(times)) - 1], 4),
    )
    for field in (
        "decisions",
        "ambiguous",
        "missing_group",
        "unassigned",
        "exact",
        "most_capacity",
        "scarcity_first",
        "ready",
    ):
        result[field] = sum(row[field] for row in rows)
    for method in ("most_capacity", "scarcity_first"):
        result["beats_" + method] = sum(r["exact"] > r[method] for r in rows)

    def ratio(n: int, d: int) -> float | None:
        return round(n / d, 6) if d else None

    for method in ("revision", "visible"):
        tp, fp, tn, fn = [sum(r[method][field] for r in rows) for field in ("tp", "fp", "tn", "fn")]
        result[method] = dict(
            tp=tp,
            fp=fp,
            tn=tn,
            fn=fn,
            precision=ratio(tp, tp + fp),
            recall=ratio(tp, tp + fn),
            fpr=ratio(fp, fp + tn),
            f1=ratio(2 * tp, 2 * tp + fp + fn),
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("measured.json"))
    args = parser.parse_args()
    events = source(args.source, args.fetch)
    cases: set[str] = set()
    rows = []
    with closing(connect(events)) as db:
        for period in shifts(events, db):
            rows.append(evaluate(period))
            cases.update(t.case for t in period.before.cases)
    stamps = sorted({r["window"] for r in rows})
    edge = stamps[3 * len(stamps) // 4]
    report = {
        "schema_version": "1",
        "events": len(events),
        "cases": len({e.case for e in events}),
        "evaluated_cases": len(cases),
        "source_sha256": read(Path("fixtures/source.json"))["sha256"],
        "networkx": nx.__version__,
        "python": platform.python_version(),
        "os": platform.system(),
        "holdout_from": edge,
        "all": aggregate(rows),
        "earlier": aggregate([r for r in rows if r["window"] < edge]),
        "holdout": aggregate([r for r in rows if r["window"] >= edge]),
    }
    args.out.write_bytes((dump(report) + "\n").encode())
    print(dump(report))


if __name__ == "__main__":
    main()
