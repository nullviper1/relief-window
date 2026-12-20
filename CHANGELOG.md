# Changes

## 1.0.0

* First public release of the snapshot v1 scheduler, CSV and UTC free/busy projection, capacity proof, HTML review, JSON, SARIF and tentative personal calendars.
* Added team-scoped offers, assignee acceptance, independent readback, serialized bookings, review evidence, escalation and aggregate stakeholder reports.
* Introduced signed event replay, backup and recovery with identity rotation. SQLite schema 2 adds saved heads, recovery locks and booking indexes to the internal schema 1 precursor.
* Published two pinned IT service log replays with a chronological split, two allocation baselines and an independent flow check.

Read the [operational boundaries](docs/operations.md) and [migration procedure](docs/maintenance.md) before enabling a new installation.
