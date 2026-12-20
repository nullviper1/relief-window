"""Offline, backup-first schema revisions. The event stream is append-only."""

import sqlite3
from contextlib import closing
from pathlib import Path

V1 = """
CREATE TABLE windows(
 tenant TEXT NOT NULL, team TEXT NOT NULL, reference TEXT NOT NULL, generation TEXT NOT NULL,
 packet BLOB NOT NULL, report BLOB NOT NULL, leader TEXT NOT NULL,
 PRIMARY KEY(tenant,team,reference));
CREATE TABLE events(
 tenant TEXT NOT NULL, team TEXT NOT NULL, reference TEXT NOT NULL, revision INTEGER NOT NULL, entry BLOB NOT NULL,
 PRIMARY KEY(tenant,team,reference,revision),
 FOREIGN KEY(tenant,team,reference) REFERENCES windows(tenant,team,reference));
CREATE TABLE bookings(
 tenant TEXT, team TEXT, reference TEXT, actor TEXT, item TEXT, start INTEGER, window INTEGER,
 PRIMARY KEY(tenant,actor,start), UNIQUE(tenant,item,window));
PRAGMA user_version=1;
"""
UPGRADES = {
    2: (
        "CREATE TABLE checkpoints(tenant TEXT, team TEXT, reference TEXT, head TEXT, PRIMARY KEY(tenant,team,reference))",
        "CREATE TABLE recovery(tenant TEXT, team TEXT, restored INTEGER, proof TEXT, PRIMARY KEY(tenant,team))",
        "INSERT INTO recovery SELECT DISTINCT tenant,team,1,NULL FROM windows",
        "CREATE INDEX by_handoff ON bookings(tenant,team,reference)",
        "CREATE INDEX by_duty ON bookings(tenant,actor,window)",
    )
}
CURRENT = max(UPGRADES)
SCHEMA = (
    V1
    + "".join(sql + ";" for target in range(2, CURRENT + 1) for sql in UPGRADES[target])
    + f"PRAGMA user_version={CURRENT};"
)


def version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def validate(db: sqlite3.Connection) -> None:
    if (
        db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
        or db.execute("SELECT service FROM config").fetchone()[0] != "relief-window/v1"
    ):
        raise ValueError("incompatible database")


def upgrade(path: Path, backup: Path) -> int:
    """Use with service stopped. Lock out writers and back up via a separate reader."""
    from .service import open_db

    with closing(open_db(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        validate(db)
        original = version(db)
        if original == CURRENT:
            return original
        if not 1 <= original < CURRENT:
            raise ValueError("unsupported database version")
        backup.touch(mode=0o600, exist_ok=False)
        with closing(open_db(path)) as reader, closing(open_db(backup)) as dst:
            reader.backup(dst)
            validate(dst)
            if version(dst) != original:
                raise ValueError("invalid pre-upgrade backup")
            dst.execute("PRAGMA journal_mode=DELETE")
        for target in range(original + 1, CURRENT + 1):
            for statement in UPGRADES[target]:
                db.execute(statement)
            db.execute(f"PRAGMA user_version={target}")
        db.execute("DELETE FROM pending")
        validate(db)
        db.commit()
        return version(db)
