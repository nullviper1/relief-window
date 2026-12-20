"""Exercise the running service in a dedicated disposable Compose project."""

import os
import secrets
import subprocess  # nosec B404
import tempfile
from pathlib import Path
from typing import Any

from relief.service import Identity, client, generate


def compose(*args: str) -> str:
    command = ["docker", "compose", *args]
    raw = subprocess.check_output(command, timeout=150, text=True)  # nosec B603
    return raw.strip()


def check(ok: bool) -> None:
    if not ok:
        raise RuntimeError("service decision mismatch")


def main() -> None:
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("relief-check-"):
        raise SystemExit("Choose a disposable relief-check- project")

    def operator(op: str, *args: str) -> str:
        return compose("exec", "-T", "api", "relief-window", op, "/state/app.db", *args)

    generation = operator("info")
    tenant = "test-" + secrets.token_hex(4)
    port = int(os.environ.get("APP_PORT", "8793"))
    with tempfile.TemporaryDirectory() as tmp:

        def enroll(role: str) -> None:
            operator("enroll", tenant, role, role, "support", generate(Path(tmp) / role))

        def call(actor: str, op: str, /, **kw: Any) -> dict[str, Any]:
            return client(
                port, Identity(tenant=tenant, actor=actor), Path(tmp) / actor, generation, op, kw
            )

        import time

        from relief.adapters import build
        from relief.history import authenticate, replay
        from scripts.example import example

        root = Path(tmp)
        for role in ("admin", "lead", "duty", "reader"):
            enroll(role)
        for actor in ("avery", "sam"):
            operator("enroll", tenant, actor, "analyst", "support", generate(root / actor))
        pin = operator("pin")

        def offer() -> tuple[str, dict[str, Any]]:
            case_dir = root / secrets.token_hex(4)
            example(case_dir, int(time.time()))
            projection = build(
                case_dir / "roster.json", case_dir / "cases.csv", case_dir / "freebusy.ics"
            )
            data = projection.model_dump()
            offered = call("lead", "offer", **data)
            check(offered["decision"] == "offer")
            ref = offered["reference"]
            for actor in ("avery", "sam"):
                work = call(actor, "mine", reference=ref)
                check(len(work["tasks"]) == 1)
                check(
                    call(actor, "accept", reference=ref, assignment=work["assignment"])["decision"]
                    == "accept"
                )
            return ref, data

        first, drift = offer()
        time.sleep(1.2)
        drift["cases"][0]["version"] += 1
        drift["captured"] = int(time.time())
        check(call("duty", "commit", reference=first, current=drift)["decision"] == "hold")
        ref, fresh = offer()
        compose("up", "-d", "--force-recreate", "--no-build", "--wait", "--wait-timeout", "100")
        fresh["captured"] = int(time.time())
        settled = call("duty", "commit", reference=ref, current=fresh)
        check(settled["decision"] == "commit")
        check(call("duty", "commit", reference=ref, current=fresh)["decision"] == "hold")
        body = authenticate(call("reader", "brief", reference=ref)["summary"], pin)
        check(body["accepted"] == 2 and "inc-" not in str(body))
        timeline = call("duty", "timeline", reference=ref)
        check(replay(timeline["events"], pin, ref, settled["head"]).phase == "commit")
        check(call("admin", "revoke", actor="sam")["decision"] == "revoked")
        check(call("reader", "brief", reference=ref)["summary"]["body"]["unavailable"] == 1)
        backup = "/state/" + tenant + ".backup"
        restored = "/state/" + tenant + ".recovered"
        operator("backup", backup)
        check(
            compose("exec", "-T", "api", "relief-window", "restore", restored, backup) != generation
        )
        check(compose("exec", "-T", "api", "relief-window", "pin", restored) != pin)
        print(
            "CSV and VFREEBUSY, signed accepts, changed ticket hold, restart, commit, replay, redaction, revocation and restore passed."
        )
        check(bool(call("admin", "audit")["events"]))


if __name__ == "__main__":
    main()
