# Relief Window

[![CI](https://github.com/nullviper1/relief-window/actions/workflows/ci.yml/badge.svg)](https://github.com/nullviper1/relief-window/actions/workflows/ci.yml)

**Can the incoming shift review every open incident before its next deadline?**

Two reviews are due at 08:45. Avery can take either. Sam can only take cloud. Sending cloud to Avery first leaves identity uncovered. Relief Window assigns Sam to cloud and Avery to identity. If Sam becomes busy, it shows exactly which commitments compete for the last eligible slot.

A local scheduler and signed handover log for SOC leads, incident commanders and managed response teams. It works from a limited ticket export and free/busy data. It never updates the ticket system, contacts responders or runs response actions.

[Download v1.0.0](https://github.com/nullviper1/relief-window/releases/tag/v1.0.0) · [Operator guide](docs/operations.md) · [Evidence and limits](docs/benchmark.md) · [Upgrades](docs/maintenance.md)

![Relief Window demo showing the handover assignment and the shortage case](docs/demo.png)

*Drawn from the real output of `relief-window demo`.*

## Try it offline

Use the Linux amd64 image archive and SHA256SUMS from the release. Validate the manifest through a trusted channel. With all assets downloaded into an empty directory, run the following in Bash.

```bash
sha256sum -c SHA256SUMS
docker load -i relief-window-1.0.0-linux-amd64.tar.gz
docker run --rm --network none --read-only --cap-drop ALL --tmpfs /tmp:size=32m relief-window:1.0.0 relief-window demo
```

Output from `relief-window demo`

```json
{
  "after_calendar_change": "hold",
  "ready": {
    "inc-104": "sam",
    "inc-108": "avery"
  },
  "rules": [
    "R2"
  ],
  "shortage": {
    "cases": [
      "inc-104",
      "inc-108"
    ],
    "missing": 1,
    "slots": [
      {
        "actor": "avery",
        "index": 0
      }
    ]
  }
}
```

This example needs one additional qualified slot before the deadline. The [HTML review](reports/example.html), [decision JSON](reports/example.json) and [SARIF](reports/example.sarif) show the same conflict. Download the HTML and open it locally. No scripts or remote assets are required.

## Run a local trial

Use Python 3.12 and a clean checkout. On Windows use `py -3.12 -m venv .venv` and `.venv\Scripts\Activate.ps1` in PowerShell. The remaining examples use Bash.

```bash
git clone --branch v1.0.0 https://github.com/nullviper1/relief-window.git
cd relief-window
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation .
relief-window demo
umask 077
python -m scripts.example private/incoming
relief-window collect private/incoming/roster.json private/incoming/cases.csv private/incoming/freebusy.ics > private/snapshot.json
relief-window plan private/snapshot.json --out private/preview
```

Open `private/preview/review.html` within your team. Each ready plan includes private, tentative calendar files in sorted responder order. Use a new directory for every run. Regenerate the example after five minutes. This preview cannot transfer ownership.

Exercise two signed handovers, one material change, a service restart, a successful reservation, revocation and recovery in a **disposable** Compose project. Choose a fresh project name starting with `relief-check-`. The final command removes that test volume.

```bash
export COMPOSE_PROJECT_NAME=relief-check-trial APP_PORT=18794
docker compose build
docker compose run --rm -T --no-deps api relief-window init /state/app.db
docker compose up -d --no-build --wait
python -m scripts.smoke
docker compose down -v
```

[Run an operator-controlled pilot](docs/operations.md) for keys, request formats, human acceptance, recovery and removal. The supported deployment is one trusted host with local storage and loopback networking. It is a shadow workflow until your own incident owner validates it.

## Decision path

```mermaid
flowchart LR
  T[Ticket projection] --> S[Versioned snapshot]
  F[UTC free and busy] --> S
  Q[Skills and coverage] --> S
  S --> M[Eligible slots and exact matching]
  M -->|Shortfall| H[Hold and explain competing cases]
  M -->|Feasible| L[Lead offers]
  L --> A[Each assignee accepts a task digest]
  A --> D[Duty officer reads sources again]
  D -->|Changed| H
  D -->|Unchanged| B[Atomic SQLite reservations]
  B --> R[Review proof or escalation]
  L --> E[Signed event history]
  A --> E
  B --> E
  R --> E
  E --> P[Aggregate stakeholder brief]
```

[Google’s incident handbook](https://sre.google/sre-book/managing-incidents/) describes explicit handoff acceptance. [PagerDuty’s team norms](https://docs.pagerduty.com/ops-guides/going-on-call/setting-team-norms) cover transfer between shifts. [incident.io](https://incident.io/changelog/2023-05-03) offers responder substitution and [ServiceNow](https://www.servicenow.com/docs/r/conversational-interfaces/advanced-work-assignment/awa-assignment-rules.html) documents skill and capacity routing. Use those native workflows where they meet the need. This service checks whether the **whole batch fits** and records whether the same people accepted the same work that remained at commit.

Each case needs a single 15-minute review in the next two hours. The planner builds a bipartite graph. A slot qualifies when its responder has the queue skill, clearance, calendar availability and authority through the finish time. A named outgoing owner cannot accept their own case. Cases enter in deadline, priority and identifier order. Augmenting paths move an earlier assignment only when that case stays covered. An alternating search from the uncovered cases finds a set of cases and all of their eligible slots. The difference in counts proves the minimum shortage for that snapshot. Changes to the roster or assumptions can change the result.

| Rule | Decision reason | Weight |
| --- | --- | ---: |
| R1 | No eligible timely slot for a case | 65 |
| R2 | Competing commitments or existing reservation | 55 |
| R3 | Changed material facts or invalid authority or state | 70 |
| R4 | Stale, future or expired time evidence | 60 |
| R5 | Missing evidence, incomplete coverage or consent | 85 |

Each distinct rule contributes once, capped at 100. Any rule blocks transfer. The score helps order the review queue and has no probability interpretation. Invalid protocol inputs and permission failures are rejected separately.

## Measured evidence

Two runs of the [public IT service log replay](docs/benchmark.md) produced identical counts. [First run](reports/benchmark.json) · [Repeat](reports/repeat.json)

| Measure | Result |
| --- | ---: |
| Source events / distinct tickets | 141,712 / 24,918 |
| Evaluated case-window pairs / distinct evaluated tickets | 35,387 / 13,913 |
| Recorded updates within 15 minutes | 1,035 |
| Missed updates using visible fields / using revisions as well | 137 / 0 |
| Revision-aware precision / recall / F1 / false-positive rate | 1.000 / 1.000 / 1.000 / 0.000 |
| Modeled placements using capacity-first / scarcity-first / exact matching | 15,865 / 15,920 / 15,976 |
| Batches agreeing with independent maximum flow | 601 of 601 |
| Planner p95 in milliseconds, first / repeat | 81.9576 / 80.5798 |

A revision is a direct record of an update. This measures consistency against the same log, including routine updates that might be harmless. It cannot estimate incident severity, missed security incidents or real analyst capacity. Staffing, skills and deadlines were modeled. All three schedulers tied on the sparse final quarter of boundaries. See the [method, exclusions and reproduction commands](docs/benchmark.md) before using these figures.

## Threat model

| Failure | Control | Remaining dependency |
| --- | --- | --- |
| Assignment goes stale | Duty readback after the last acceptance, material digest and expiry | Accurate source export, time and independent operator |
| Commands repeat after a restart | Persisted, expiring nonce and intent-bound single-use ticket | Trusted local transport and key custody |
| Two handovers compete | Serialized transaction checks tenant-wide cases and responder slots | All participating teams use the same service and stable identifiers |
| A responder leaves | Active role lookup on every call and again at commit, explicit escalation | Human incident commander monitors availability |
| Evidence changes or disappears | Signed receipts, hash links and an independently retained head | Service host, signing key and external checkpoint remain trusted |
| Stakeholders receive sensitive case detail | Separate signed counts-only brief and bounded projections | Small groups, metadata and local files can still identify people |

## Verification and support

```bash
ruff check .
ruff format --check .
mypy --strict
bandit -q -r relief scripts
python -m pytest --cov=relief --cov-fail-under=80 -q
python -m scripts.verify
```

[Snapshot v1](docs/snapshot-v1.schema.json) · [Workflow contract](docs/operations.md) · [Release and recovery](docs/maintenance.md) · [Security policy](SECURITY.md) · [Changelog](CHANGELOG.md)

Source under [MIT](LICENSE). The replay data is separately licensed under CC BY 4.0. See the [attribution](docs/benchmark.md).
