"""Exercise the documented command line without a shell or a network."""

import json
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from relief.cli import main
from relief.contracts import Json, digest, encode
from relief.history import ZERO, sign


def run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str, code: int = 0
) -> Json:
    monkeypatch.setattr(sys, "argv", ["relief-window", *args])
    if code:
        with pytest.raises(SystemExit) as error:
            main()
        assert error.value.code == code
    else:
        main()
    result = capsys.readouterr()
    if code == 2:
        assert "Operation failed" in result.err
        return {}
    return dict(json.loads(result.out))


def test_documented_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def cmd(*args: str, code: int = 0) -> Json:
        return run(monkeypatch, capsys, *args, code=code)

    assert cmd("demo")["rules"] == ["R2"]
    assert cmd("schema")["title"] == "Snapshot"
    raw = cmd("collect", "fixtures/roster.json", "fixtures/cases.csv", "fixtures/freebusy.ics")
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.write_bytes(encode(raw))
    new.write_bytes(encode(dict(raw, captured=raw["captured"] + 1)))
    assert (
        cmd("plan", str(old), "--out", str(tmp_path / "preview"), "--at", "1800000000")["decision"]
        == "ready"
    )
    assert cmd("compare", str(old), str(new), "--at", "1800000002")["decision"] == "ready"
    assert (
        cmd(
            "plan",
            "fixtures/shortage.json",
            "--out",
            str(tmp_path / "hold"),
            "--at",
            "1800000000",
            code=1,
        )["risk"]
        == 55
    )
    new.write_bytes(b'{"team":"a","team":"b"}')
    cmd("compare", str(old), str(new), code=2)


def test_verify_and_replay(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    k = Ed25519PrivateKey.generate()
    pin = k.public_key().public_bytes_raw().hex()
    ref = digest("test")
    envelope = sign(
        k,
        dict(
            kind="event",
            actor="lead",
            action="offer",
            at=1800000000,
            sequence=1,
            previous=ZERO,
            reference=ref,
        ),
    )
    p = tmp_path / "current"
    p.write_bytes(encode(envelope))
    assert run(monkeypatch, capsys, "verify", str(p), pin)["reference"] == ref
    p.write_bytes(encode({"events": [envelope]}))
    assert (
        run(monkeypatch, capsys, "replay", str(p), pin, ref, digest(envelope))["phase"] == "offered"
    )
    run(monkeypatch, capsys, "replay", str(p), pin, ref, ZERO, code=2)
