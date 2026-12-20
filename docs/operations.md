# Running a handover

## Deployment boundary

Start with a disposable rehearsal using [the example](../README.md#run-a-local-trial). A real pilot requires a trusted local operator station, Python 3.12 for the CLI, a current Docker Engine with Compose v2, local encrypted storage and a synchronized clock. The service has a single SQLite writer. Keep it on loopback, isolated from untrusted local accounts and containers. Restrict other access to the Docker network. No TLS, external identity connector, paging, high availability or background polling is included.

Before onboarding, name the incident commander who keeps responsibility whenever the process stops. Choose a case namespace unique across that tenant. One actor has one role and one team per tenant. Avoid multiple handles for one person. Use a separate tenant for each client, preferably separate deployments. Never share keys.

Use a fixed Compose project name to retain the right volume. Run these commands from the checkout in a fresh Bash session. Use a private directory outside version control and owner-only permissions. The first initialization creates a database, generation and service signing key. Do it only once.

```bash
umask 077
export COMPOSE_PROJECT_NAME=relief-pilot APP_PORT=8793
docker compose build
docker compose run --rm -T --no-deps api relief-window init /state/app.db
docker compose up -d --no-build --wait
curl --fail --silent http://127.0.0.1:8793/healthz
ops() {
  docker compose exec -T api relief-window "$1" /state/app.db "${@:2}"
}
generation=$(ops info)
pin=$(ops pin)
printf '%s\n' "$generation" "$pin"
```

Record the generation and signing public key in an authenticated store outside Docker. Provision them independently to each participant. Operators protect the service key. Each actor runs `relief-window keygen` on their own trusted workstation and transfers only the printed public key for enrollment. Keep each key file in an encrypted account-specific directory. On Windows enforce NTFS ACLs explicitly. The complete loopback rehearsal below assumes a single test operator. Real approvals require different people and separate key custody.

```bash
scratch=$(mktemp -d)
for actor in admin lead duty reader avery sam
do
  role=$actor
  if [[ $actor == avery || $actor == sam ]]; then role=analyst; fi
  public=$(relief-window keygen "$scratch/$actor.key")
  ops enroll north "$actor" "$role" support "$public"
done
signed() {
  relief-window call --port "$APP_PORT" -- north "$1" "$2" "$scratch/$1.key" "$generation"
}
```

## Ticket and availability contract

Use [snapshot v1](snapshot-v1.schema.json) for a direct JSON integration. Use integer UTC Unix seconds. Lowercase handles are at most 64 characters. Reject unknown fields, duplicate identities, duplicate slots, duplicate queue membership or duplicate JSON keys. Use `null` for an unassigned prior owner. If you cannot distinguish unknown ownership from a genuinely unassigned case, set `complete` to false. Null qualification fields, unknown queue, tier or due time all cause a hold. In the direct format `free` is an explicit list of zero-based quarter hours 0 through 7.

Alternatively combine three restricted UTF-8 files with `collect`. The files are projections produced by a trusted local exporter. Each input is limited to 4 MiB.

* [CSV example](../fixtures/cases.csv) uses exactly `number,sys_mod_count,priority,assignment_group,assigned_to,due_date,u_clearance,u_next_action`. Map local fields into those columns and pseudonymize every handle consistently. Use monotonically increasing integer revisions, priorities 1 through 4 with 1 most urgent, tiers 1 through 3 and a UTC timestamp such as `20270115T084500Z`. Allowed next reviews are triage, containment, validation, communication and escalation. No ticket text or contact details.
* [Roster](../fixtures/roster.json) contains the team, capture time, quarter-hour window, completeness attestation and 1–96 profiles. Only whole slots inside shift bounds count. Credentials must remain valid through the end of the slot. Check pagination, query scopes, queue membership, revocations, clock offsets and calendar authorization before setting `complete`. If there are more than 512 cases, stop and reconcile resources externally. Splitting a shared pool loses joint feasibility.
* [Calendar](../fixtures/freebusy.ics) accepts a strict [RFC 5545](https://www.rfc-editor.org/rfc/rfc5545.html) subset. One VCALENDAR, VERSION 2.0, PRODID and one VFREEBUSY per person with unique UID, DTSTAMP, DTSTART, DTEND and X-RELIEF-ACTOR. Times must be UTC seconds, cover the entire two hours and be issued less than 300 seconds before capture. FREEBUSY takes up to 128 explicit start/end periods per person. Default busy, BUSY, BUSY-TENTATIVE and BUSY-UNAVAILABLE are blocking. An overlap of one second removes a slot. Touching endpoints are allowed. Expand recurrences, time zones and durations upstream. Do not submit calendar descriptions. Absence of busy periods is a positive claim of availability.

## Human acceptance

The demonstration generates toy sources twice. Run it within a single quarter-hour. If the window changes between exports or a command fails, stop and review the decision. Use a **new independent export of the original window** in real use. Replacing the timestamp on an old file defeats the freshness check. Keep tentative reminders separate from the live calendar until after commit.

```bash
set -euo pipefail
project() {
  python -m scripts.example "$1"
  relief-window collect "$1/roster.json" "$1/cases.csv" "$1/freebusy.ics"
}
project "$scratch/before" > "$scratch/packet.json"
signed lead offer < "$scratch/packet.json" > "$scratch/offered.json"
python -c 'import json,sys; print(json.dumps({"reference":json.load(sys.stdin)["reference"]}))' < "$scratch/offered.json" > "$scratch/ref.json"
signed duty review < "$scratch/ref.json"
for actor in avery sam
do
  signed "$actor" mine < "$scratch/ref.json" > "$scratch/$actor.json"
  cat "$scratch/$actor.json"
  read -r -p "$actor accepts the displayed reviews? Enter yes to sign. " consent
  [[ "$consent" == yes ]] || exit 1
  python -c 'import json,sys; r=json.load(sys.stdin); print(json.dumps({k:r[k] for k in ("reference","assignment")}))' < "$scratch/$actor.json" | signed "$actor" accept
done
sleep 1
project "$scratch/after" > "$scratch/current.json"
python -c 'import json,sys; r,c=[json.load(open(f)) for f in sys.argv[1:]]; print(json.dumps({**r,"current":c}))' "$scratch/ref.json" "$scratch/current.json" | signed duty commit > "$scratch/commit.json"
cat "$scratch/commit.json"
signed reader brief < "$scratch/ref.json" > "$scratch/brief.json"
relief-window verify "$scratch/brief.json" "$pin"
signed duty timeline < "$scratch/ref.json" > "$scratch/history.json"
ref=$(python -c 'import json,sys; print(json.load(sys.stdin)["reference"])' < "$scratch/ref.json")
head=$(python -c 'import json,sys; print(json.load(sys.stdin)["head"])' < "$scratch/commit.json")
relief-window replay "$scratch/history.json" "$pin" "$ref" "$head"
printf '{}' | signed duty metrics
```

The CLI uses exit 0 for successful commands, 1 for policy holds and 2 for invalid local input, denied HTTP requests or service errors. Stop on any nonzero return. Operators must independently pin every latest head they intend to rely on. Reading a head from the same untrusted file as its history cannot establish completeness. An isolated signed brief is a statement of counts at its issuance time. Verify its age and source separately. It omits the reference to avoid correlation and cannot identify a case or prove current ownership.

## Lifecycle and API v1

```mermaid
stateDiagram-v2
    [*] --> Offered
    Offered --> Offered: accept
    Offered --> Declined: decline
    Offered --> Withdrawn: withdraw
    Offered --> Expired: start reached
    Offered --> Invalidated: material change
    Offered --> Committed: all accept and duty confirms
    Committed --> Committed: resolve individual review
    Committed --> Closed: all finished
    Committed --> Escalated: all resolved with escalation
```

Readiness requires a nonempty complete packet, a capture age of 0–299 seconds and a start strictly ahead by at most an hour. Every case uses one 900-second review slot. A duty readback must be newer than the offer and final acceptance, at most 89 seconds old and before the window. It must preserve the case set, versions, roster, calendar and all other material fields. Case and roster ordering, ordering inside free/queue lists and capture time are excluded from the material hash. A stale readback needs another export. A material change to an otherwise timely readback invalidates the offer. An accepted offer reserves nothing until commit. A conflict keeps the existing reservation. The team must replan. Every handover remains local to this system. Record ownership separately in the source system and verify it there.

| Command | Who | JSON payload and result |
| --- | --- | --- |
| offer | lead | Full packet. Returns reference and signed offer or policy decision |
| review | lead, duty, admin | Reference. Restricted packet, plan, head, waiting and pending reviews |
| mine | assigned analyst | Reference. Own tasks and assignment digest |
| accept, decline | assigned analyst | Reference and assignment digest. A decline ends the offer |
| withdraw | offering lead, admin | Reference. Ends an open offer |
| commit | duty | Reference and `current` packet. On success returns receipt and head |
| finish | assigned analyst | Reference, case and `proof` digest of external evidence. Allowed from scheduled start |
| escalate | admin | Same payload. Releases a booking after external escalation, counted separately |
| brief | enrolled team member | Reference. Signed aggregate only |
| timeline | lead, duty, admin | Reference. Ordered signed events. Archived generations restricted to admin |
| metrics | lead, duty, admin | Empty object. Team pending count, overdue slots and recovery flag |
| audit | admin | Optional integer `after` sequence. Up to 100 tenant audit entries, excluding audit reads |
| revoke | admin | `actor` handle. Tenant-wide, immediate and irreversible for that identity. Cannot self-revoke |
| reconcile | admin | `proof` digest. Clears team recovery lock and legacy reservations after external reconciliation |

Reference payloads are JSON objects with a `reference` property. Pass the **offer** reference, not the offline snapshot digest. Proof fields are SHA-256 hex of a separately retained artifact. This service checks their shape, not whether a human performed the task. Obtain real evidence before submitting one. Review overdue counts and unavailable assignees at every boundary. Serve no new assignment to a revoked principal. Escalate externally first, then record the evidence. Open commitments survive a revocation. There is no automatic cancellation or notification.

The loopback API accepts POSTs at `/v1/challenge`, `/v1/exchange` and `/v1/call`. Send bounded application/json with Content-Length, no Origin or query. [Wire models and client](../relief/service.py) define canonical serialization. A challenge binds tenant, actor, operation, SHA-256 of sorted compact JSON, generation, a nonce and a 30-second deadline. Sign the returned challenge with Ed25519 over `relief-window/v1/` followed by canonical JSON bytes. Exchange it once for a random 45-second single-command ticket. At most 64 pending proofs per identity. The call carries the original intent, ticket and exact payload. A 200 still requires inspecting the decision. HTTP 400, 403 and 503 indicate invalid input, denied authority and service unavailability. After uncertain delivery inspect review and timeline before retrying. [Event verification](../relief/history.py) checks service signatures and continuity. It does not reconstruct eligibility from history or retain client private keys.

## Trial acceptance and closure

Start with 20 shadow handovers in one team. Compare with the current allocation and an independent duty review. Require no prohibited placements, no false transfers after a changed revision, zero personal details in briefs, a documented reason for every hold and one successful isolated restore. Time the extra review work. Stop if either process could delay live incident response. [Maintenance](maintenance.md) covers backups, keys, upgrades, retention and removal.
