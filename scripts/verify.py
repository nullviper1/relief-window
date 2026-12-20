"""Offline review gates for the documented v1 contract and pinned reference replay."""

import json
import re
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

import jsonschema
from pydantic import ValidationError

from relief.commands import export
from relief.contracts import Json, Snapshot, read
from relief.engine import plan


def classify(record: Json) -> list[str]:
    try:
        return list(plan(Snapshot.model_validate(record), 1800000000)["rules"])
    except ValidationError:
        return ["invalid"]


def check(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def comparable(path: Path) -> Json:
    data = read(path)
    for key in ("os", "python"):
        del data[key]
    for split in ("earlier", "holdout", "all"):
        for key in ("p50_ms", "p95_ms"):
            check(data[split].pop(key) >= 0, "latency")
    return data


def main() -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf8"))
    package = config["project"]
    build_pins = Path("requirements-build.in").read_text().splitlines()
    check(build_pins == config["build-system"]["requires"], "build input")
    build_lock = Path("requirements-build.txt").read_text()
    check(all(f"\n{pin} " in build_lock for pin in build_pins), "build lock")
    for dev in [False, True]:
        extra = (
            package["optional-dependencies"]["dev"] + config["build-system"]["requires"]
            if dev
            else []
        )
        name = "requirements-dev.txt" if dev else "requirements.txt"
        pins = set(re.findall(r"^([A-Za-z0-9_.-]+==[^\s]+)", Path(name).read_text(), re.M))
        check(set(package["dependencies"] + extra) <= pins, name)
    for file in ("Dockerfile", "docker-compose.yml", ".github/workflows/ci.yml"):
        expected = package["name"] + ("==" if file == "Dockerfile" else ":") + package["version"]
        check(expected in Path(file).read_text(), file)
    schema = read(Path("docs/snapshot-v1.schema.json"))
    check(schema == Snapshot.model_json_schema(), "review schema change")
    jsonschema.Draft202012Validator.check_schema(schema)
    controls = json.loads(Path("fixtures/benchmark_data.json").read_bytes())
    check(len({c["name"] for c in controls}) == len(controls) == 20, "regression count")
    for c in controls:
        check(classify(c["record"]) == c["expected"], c["name"])
    benchmark = comparable(Path("reports/benchmark.json"))
    check(benchmark["source_sha256"] == read(Path("fixtures/source.json"))["sha256"], "source")
    for other in ["reports/repeat.json", *sys.argv[1:]]:
        check(benchmark == comparable(Path(other)), f"outcomes changed in {other}")
    short = Snapshot.model_validate(read(Path("fixtures/shortage.json")))
    result = plan(short, 1800000000)
    result.update(evaluated=1800000000, historical=True)
    with TemporaryDirectory() as d:
        out = Path(d) / "review"
        export(result, 1800000000, out)
        for kind in ["html", "json", "sarif"]:
            artifact = ("review" if kind == "html" else "schedule") + "." + kind
            check(
                (out / artifact).read_text(encoding="utf8")
                == Path("reports/example." + kind).read_text(encoding="utf8"),
                artifact,
            )
    print(
        "Verified schema, locks, container versions, 20 regressions, example reports and replay agreement."
    )


if __name__ == "__main__":
    main()
