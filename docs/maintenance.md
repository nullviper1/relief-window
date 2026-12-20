# Maintenance and recovery

## Contract and release policy

The public API prefix is `/v1`. Snapshot and receipt schema versions are `"1"`. The SQLite file uses `PRAGMA user_version=2`. Release numbers follow semantic versioning. Treat changes to signed serialization, required fields, existing meanings, identity scope or time units as breaking changes. Strict clients and servers must opt into new fields via a new version. Keep old verifiers, public pins, heads and sample files until retention ends. Never re-sign history to hide a change.

Before a rollout record the running commit, package version, base image digest, image identifier, generation, public key, storage path and last externally retained receipt for every open handover. Track `GET /healthz`, disk headroom, clock synchronization, API refusals, prolonged pending work and `metrics.overdue_slots` from the signed metrics operation. A healthy writer cannot prove that sources are fresh. A 503, time rollback, shortage or unavailable assignee returns the decision to the incident commander. Do not force a clock change to complete an assignment.

## Patching

Dependabot checks pip, Docker and Actions weekly. Use a reviewed branch. Update direct pins in `pyproject.toml` and mirror the build backend in `requirements-build.in`. Use an approved version of uv and a trusted index. Regenerate for all target platforms and inspect package, wheel and hash diffs. Use `--upgrade-package NAME` for a targeted transitive refresh. Do not accept a changed hash without verifying its origin.

```bash
uv pip compile requirements-build.in --python-version 3.12 --universal --generate-hashes -o requirements-build.txt
uv pip compile pyproject.toml --python-version 3.12 --generate-hashes --universal -o requirements.txt
uv pip compile pyproject.toml --extra dev --python-version 3.12 --generate-hashes --universal -o requirements-dev.txt
docker buildx imagetools inspect python:3.12-slim
```

Review the publisher, platforms and release notes before replacing both FROM digests. Pin workflow actions to reviewed commits. Update the package version, install constraint, Compose image, workflow smoke image and runbooks together. Recreate the virtual environment from the hash lock, then run [verification](../README.md#verification-and-support), the full [reference replay](benchmark.md) and the disposable Compose rehearsal from a fresh build. Rehearse those steps on an isolated copy of local data. CI gates Linux and Windows v1 compatibility, migration, failed-upgrade rollback, service recovery and deployment. Preserve the last working wheel, image and matching database backup. Publishing a checksum beside a file detects mismatches but requires separate trust in the publisher.

## Backup and restore

The service uses SQLite WAL. Never copy a live database file alone. The backup command exports a consistent SQLite copy into a new path. Use a different name each time. The following Bash example uses a dedicated Compose project from the [runbook](operations.md). Stop new admissions, record all external checkpoints and store an encrypted copy **off the service host**. A backup inside the Docker volume alone is insufficient.

```bash
umask 077
archive=$(mktemp -d)
name="backup-$(date -u +%Y%m%dT%H%M%SZ).db"
docker compose exec -T api relief-window backup /state/app.db "/state/$name"
docker compose cp "api:/state/$name" "$archive/$name"
python - "$archive/$name" <<'PY'
import pathlib, sqlite3, sys
path = pathlib.Path(sys.argv[1]).resolve()
with sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True) as db:
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    assert db.execute("PRAGMA user_version").fetchone()[0] == 2
    assert db.execute("SELECT service FROM config").fetchone()[0] == "relief-window/v1"
PY
sha256sum "$archive/$name"
```

Use the application backup command’s standalone file only. Protect its digest and signing public key independently. The backup omits private keys. Exercise restore on a **different new volume**. Verify the file against the recorded digest first. The following assumes the same shell variables and a readable backup in a protected directory. Stream the file into the isolated volume as the regular service user.

```bash
export COMPOSE_PROJECT_NAME=relief-recovery APP_PORT=18795
docker compose run --rm -T --no-deps api python -c 'import os,shutil,sys
os.umask(0o077)
with open("/state/source.db","xb") as out:
    shutil.copyfileobj(sys.stdin.buffer,out)' < "$archive/$name"
docker compose run --rm -T --no-deps api relief-window restore /state/app.db /state/source.db
docker compose up -d --no-build --wait
docker compose exec -T api relief-window pin /state/app.db
```

Restore rotates the generation and signer, disables identities and clears pending proofs. Enroll new handles with fresh keys using the operator guide. Each team with history starts in recovery hold. Verify archived timelines with the **previous** pin and independent heads. Compare each open reservation with the live tickets and any later external records. Obtain approval and hash a protected reconciliation report. Only then send `reconcile` with its proof digest using a fresh admin for that team. This releases **all** old bookings for the team. It leaves prior timelines archived. Rebuild current offers and get new acceptances. Never run two writers against the same authoritative work. Do not promote the recovery instance until operator signoff.

## Offline upgrades

Stop the service. With the reviewed new wheel, run `relief-window upgrade PATH_TO_WORKING_COPY PATH_TO_NEW_BACKUP` on a standalone copy. For Compose use `docker compose run --rm -T --no-deps api relief-window upgrade /state/app.db /state/before-v2.db` on the isolated staging volume before starting it. The internal schema 1 precursor upgrades to 2 after an integrity-checked backup. Existing streams become read-only and need reconciliation. Current version is a no-op. Unsupported versions fail. Changes run in a single transaction. A failed DDL statement rolls back. To recover, quarantine the failed copy and use a new copy of the verified backup with the last compatible binary. Inspect version, integrity and counts before retrying the migration with a new backup path. Use the restore procedure to rotate trust before bringing a recovered copy online. Never start a previous binary against a newer schema. [Failure injection tests](../tests/test_upgrade.py) check recovery after a destructive statement inside a failed migration.

## Data lifecycle and retirement

Store all working files under account-specific permissions on encrypted disks. Ticket and responder pseudonyms, schedule files, raw calendar projections, receipts, audit and even counts can be sensitive. Protect both data and signing keys. The application has no automatic deletion or row-level redaction. Use a short, separately approved retention period per pilot. Segment pilots by volume. At exit, reconcile all pending commitments in the source system, export required evidence, revoke access and stop the correct project with `docker compose down`. Confirm volume and backup retention with the data owner. Only for an approved, disposable project, `docker compose down -v` removes its volumes. Independently retire exported files, backups and keys using your storage policy. Remove the dedicated virtual environment or image only after confirming it is unused.
