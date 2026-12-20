"""Upgrade the precursor schema, inject a DDL failure and exercise recovery."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from relief.migrations import CURRENT, UPGRADES, V1, upgrade, validate, version
from relief.service import BASE, SERVICE, Service, generate, open_db, provision


@pytest.fixture
def legacy(tmp_path: Path) -> Path:
    path = tmp_path / "legacy.db"
    path.touch()
    generate(path.with_name(path.name + ".key"))
    with closing(open_db(path)) as db:
        db.executescript(BASE + V1)
        db.execute("INSERT INTO config VALUES('old',?,1)", (SERVICE,))
        db.execute("INSERT INTO windows VALUES('t','team','ref','old',X'7b7d',X'7b7d','lead')")
        db.execute("INSERT INTO bookings VALUES('t','team','ref','a','case',1800000900,1800000900)")
        db.execute("INSERT INTO pending VALUES('ticket','ticket','t','a',X'00',50)")
        db.execute("PRAGMA journal_mode=WAL")
    return path


def test_upgrade_and_recover(legacy: Path) -> None:
    backup = legacy.with_suffix(".before")
    with pytest.raises(ValueError):
        Service(legacy)
    assert upgrade(legacy, backup) == CURRENT
    assert upgrade(legacy, backup) == CURRENT
    assert Service(legacy).generation == "old"
    with closing(open_db(legacy)) as db:
        assert db.execute("SELECT restored FROM recovery").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM pending").fetchone()[0] == 0
        assert db.execute("SELECT item FROM bookings").fetchone()[0] == "case"
    with closing(open_db(backup, readonly=True)) as db:
        validate(db)
        assert version(db) == 1
        assert db.execute("SELECT COUNT(*) FROM pending").fetchone()[0] == 1


def test_failed_migration_rollback_and_backup(
    legacy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = legacy.with_suffix(".before")
    with monkeypatch.context() as patch:
        patch.setitem(
            UPGRADES, 2, (*UPGRADES[2], "DELETE FROM bookings", "INSERT INTO nonexistent VALUES(1)")
        )
        with pytest.raises(sqlite3.OperationalError, match="nonexistent"):
            upgrade(legacy, backup)
    for path in (legacy, backup):
        with closing(open_db(path)) as db:
            validate(db)
            assert version(db) == 1
            assert db.execute("SELECT item FROM bookings").fetchone()[0] == "case"
            assert not db.execute("SELECT name FROM sqlite_schema WHERE name='recovery'").fetchone()
    with pytest.raises(FileExistsError):
        upgrade(legacy, backup)
    candidate = legacy.with_suffix(".candidate")
    candidate.write_bytes(backup.read_bytes())
    assert upgrade(candidate, legacy.with_suffix(".second")) == CURRENT
    restored = legacy.with_suffix(".restore")
    assert provision(restored, candidate) != "old"
    assert Service(restored).generation != "old"
    with closing(open_db(restored)) as db:
        assert db.execute("SELECT restored FROM recovery").fetchone()[0] == 1
        assert db.execute("SELECT item FROM bookings").fetchone()[0] == "case"


def test_unrecognized_schema(legacy: Path) -> None:
    backup = legacy.with_suffix(".before")
    with closing(open_db(legacy)) as db:
        db.execute("PRAGMA user_version=999")
    with pytest.raises(ValueError):
        upgrade(legacy, backup)
    assert not backup.exists()
