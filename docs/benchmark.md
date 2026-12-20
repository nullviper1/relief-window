# What the replay measures

**Question 1.** How often does a shift report become stale while common visible fields stay the same?

**Question 2.** With a fixed pool of eligible 15-minute reviews, does exact allocation cover more cases than simple assignment rules?

These are separate experiments. Neither measures a real incident response team's effectiveness.

## Reproduction

With the [development environment](../README.md#run-a-local-trial) active, run from the checkout root. The only network step downloads one public archive when absent. Supply an existing copy at the same path and omit `--fetch` for offline use.

```bash
python scripts/evaluate.py private/uci.zip --fetch --out private/run.json
python -m scripts.verify private/run.json
python -m pytest tests/test_engine.py tests/test_workflow.py -q
```

The verifier requires exact equality of counts, scores, splits, source digest and reference library version against both reports. It ignores OS, Python patch version and timings. The optional manual GitHub Actions workflow repeats the full download on Linux. Routine push CI checks offline reference consistency and 20 labeled regressions. Regression fixtures are excluded from all measurements.

## Attribution and population

Claudio Amaral, Marcelo Fantinato and Sarajane Peres (2018). [Incident management process enriched event log](https://doi.org/10.24432/C57S4H). [UCI Machine Learning Repository](https://archive.ics.uci.edu/dataset/498/incident%2Bmanagement%2Bprocess%2Benriched%2Bevent%2Blog). Licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The source is an anonymized ServiceNow IT service management log. [Manifest](../fixtures/source.json) records the URL, member, byte count and SHA-256. The raw archive stays local.

[Transformation](../scripts/corpus.py) selects eight fields, normalizes pseudonymous labels, parses minute-resolution times as UTC for replay only, and sorts by timestamp, revision and case. It preserves missing markers as unknown. No incident text, calendar details or row-level source data is published.

* 141,712 events belonging to 24,918 tickets. At each eight-hour boundary, keep the latest active, unresolved version of each ticket touched during the previous eight hours. Quiet older open cases do not enter this cohort.
* 596 nonempty boundaries, 35,387 observations of 13,913 distinct tickets. Repeated observations are correlated. Batches beyond 512 are split in sorted identifier order, giving 601 batches. Capacity is reset across chunks, so sums cannot establish whole-shift staffing feasibility.
* 5,392 observations lack a group and 10,158 lack a current assignee. Unknown groups have no eligible edges. A missing assignee is modeled as unassigned. For a pilot, require explicit confirmation of that distinction.

## Revision experiment

A positive label means at least one update for an existing cohort ticket at or after the boundary and strictly before 15 minutes have elapsed. A separate SQLite query selects those IDs directly by event time. The visible comparator checks active flag, incident state, owner, assignment group and priority at the two endpoints. The revision-aware comparison checks case fields including modification count and notices removals. In this sample no updated case ended with a non-increasing revision. Both methods see the same underlying records.

| Check | TP | FP | FN | TN | Precision | Recall | F1 | FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Visible fields | 898 | 0 | 137 | 34,352 | 1.000000 | 0.867633 | 0.929126 | 0 |
| Revision and case | 1,035 | 0 | 0 | 34,352 | 1.000000 | 1.000000 | 1.000000 | 0 |

These are update-detection metrics. Every recorded edit counts, even a harmless one. This is a consistency check of a deterministic guard against its own source system. An incomplete feed could hide the same edit from both paths. New tickets are outside this experiment. The live readback also detects additions. This retrospective 15-minute interval tests the comparison function independently of the shorter online freshness limits.

## Capacity experiment

For each boundary, construct a **modeled** roster of up to 24 most recently assigned people observed between 28 days and eight hours before it. A previous assignment to a group is a proxy for a skill. Assume everyone is cleared at tier 1 and free for eight 15-minute slots. Map priorities 1–4 to deadlines of 15, 30, 60 and 120 minutes. Exclude the current owner. The archive cannot verify any individual's qualification, actual availability or review duration.

[Reference implementation](../scripts/evaluate.py) compares deadline-order placement on the least-loaded eligible person, adaptive fewest-choices-first placement on that same pool, and exact matching. Ties prefer earlier slots and then alphabetical handles. The first heuristic draws on [capacity routing](https://www.servicenow.com/docs/r/conversational-interfaces/advanced-work-assignment/awa-assignment-rules.html). No vendor product was run. For every batch a separately constructed NetworkX preflow-push graph verifies cardinality. The evaluator checks unique reservations, eligibility and the entire neighborhood of each shortage witness.

| Allocation | Tentative placements | Batches where exact placed more |
| --- | ---: | ---: |
| Most capacity | 15,865 | 51 |
| Scarcity first | 15,920 | 37 |
| Exact | 15,976 | 0 |

The gain is 111 or 56 placements, respectively. Only 185 batches were ready as a whole. Tentative placements on held batches cannot be committed. No deadline success or labor saving can be inferred. No optimization for continuity, fairness, time off, multi-person tasks or variable task duration is modeled.

The last 149 boundaries, beginning at Unix time 1476835200, contain only 358 observations and seven changes. Visible fields missed one. The three schedulers tied at 237 placements. All assignment gains occurred in the earlier segment. This sparse tail is weak evidence for future gains, especially for small teams. Test against the customer's actual queue and routing rules.

## Timing

Windows, CPython 3.12.16, NetworkX 3.7. One `perf_counter_ns` interval per already parsed batch around `plan`, including graph construction, matching, shortage, digest and decision formatting. Median and nearest-rank p95 over all 601 batches exclude file reading, network flow verification, rendering, HTTP, SQLite and human time.

| Run | Median ms | p95 ms |
| --- | ---: | ---: |
| [First](../reports/benchmark.json) | 0.9857 | 81.9576 |
| [Repeat](../reports/repeat.json) | 0.8144 | 80.5798 |

The static reports are reproducibility evidence for this revision. Treat any change to the archive digest, labels, split, eligibility logic or comparator as a new study. Record full conditions and retain earlier results.
