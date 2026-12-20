"""Generate a working UTC export for a two-person handover."""

import argparse
import time
from pathlib import Path

from relief.adapters import stamp
from relief.commands import sample
from relief.report import dump


def example(root: Path, now: int) -> None:
    root.mkdir(parents=True, mode=0o700)
    data = sample(now, "support")
    window = data["window"]
    people = []
    calendar = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Relief Window//Free Busy 1//EN"]
    for analyst in data["responders"]:
        actor = analyst["actor"]
        analyst.pop("free")
        people.append(dict(**analyst, shift_start=window - 60, shift_end=window + 7200))
        calendar.extend(
            [
                "BEGIN:VFREEBUSY",
                f"UID:{actor}@desk.invalid",
                f"DTSTAMP:{stamp(now)}",
                f"DTSTART:{stamp(window)}",
                f"DTEND:{stamp(window + 7200)}",
                f"X-RELIEF-ACTOR:{actor}",
                f"FREEBUSY:{stamp(window + 900)}/{stamp(window + 7200)}",
                "END:VFREEBUSY",
            ]
        )
    (root / "freebusy.ics").write_bytes(("\r\n".join([*calendar, "END:VCALENDAR", ""])).encode())
    header = "number,sys_mod_count,priority,assignment_group,assigned_to,due_date,u_clearance,u_next_action"
    rows = [
        header,
        f"inc-104,6,1,cloud,old-watch,{stamp(window + 900)},1,validation",
        f"inc-108,6,1,identity,old-watch,{stamp(window + 900)},2,validation",
    ]
    (root / "cases.csv").write_bytes(("\n".join(rows) + "\n").encode())
    settings = dict(team="support", window=window, captured=now, complete=True, people=people)
    (root / "roster.json").write_bytes((dump(settings) + "\n").encode())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    example(p.parse_args().folder, int(time.time()))
