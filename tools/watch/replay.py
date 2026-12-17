#!/usr/bin/env python3
"""Replay saved dashboard captures through the watch and score it.

Captures are text files named YYYY-MM-DDTHH-MM[_anything].txt in the
restaurant's local time, one per check. An optional incidents.json, written by
restaurant staff and never by the watch, is the ground truth:

    {"from": "2026-11-20T18:00", "to": "2026-11-20T19:15",
     "incidents": [{"at": "2026-11-20T18:10", "code": "items_paused", "note": "..."}]}

A plain list of incidents also works; the window is then first to last capture.

    python3 -m tools.watch.replay tests/fixtures/wolt --workspace workspace.example.json

Scoring is per scheduled 15-minute slot in opening hours, so a missing capture
counts as a failed check, two captures in one slot count once, and checks after
closing don't inflate the rate. Each alert can match one incident at most.
Without a staff log, recall and false alerts are reported as not evaluated.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from .core import INCIDENT_CODES, AuditLog, WatchState, evaluate, is_open, local_time, verified
from .wolt import WoltAdapter

ADAPTERS = {"wolt": WoltAdapter}
CHECK_INTERVAL = timedelta(minutes=15)


def _slot(t: datetime) -> datetime:
    return t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)


def load_snapshots(folder: Path) -> list[tuple[datetime, str, str]]:
    if not folder.is_dir():
        raise FileNotFoundError(f"no such folder: {folder}")
    out = []
    for p in sorted(folder.glob("*.txt")):
        stamp = p.stem.split("_")[0]
        try:
            at = datetime.strptime(stamp, "%Y-%m-%dT%H-%M")
        except ValueError:
            raise ValueError(f"capture name must start with YYYY-MM-DDTHH-MM: {p.name}") from None
        out.append((at, p.name, p.read_text(encoding="utf-8")))
    if not out:
        raise ValueError(f"no captures in {folder}")
    return sorted(out)


def load_log(path: Path, ws: dict) -> dict | None:
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    log = {"incidents": raw} if isinstance(raw, list) else raw
    if not isinstance(log, dict) or not isinstance(log.get("incidents"), list):
        raise ValueError(f"{path.name}: expected a list of incidents or an object with 'incidents'")

    def t(s):
        return local_time(ws, datetime.fromisoformat(s))

    incidents = []
    for i in log["incidents"]:
        if not isinstance(i, dict) or "at" not in i or i.get("code") not in INCIDENT_CODES:
            raise ValueError(f"{path.name}: each incident needs 'at' and a code from {INCIDENT_CODES}: {i}")
        incidents.append({**i, "at": t(i["at"])})
    return {"from": t(log["from"]) if log.get("from") else None,
            "to": t(log["to"]) if log.get("to") else None,
            "incidents": sorted(incidents, key=lambda i: i["at"])}


def replay(folder: Path, ws: dict, platform: str = "wolt", baseline: dict | None = None,
           audit: AuditLog | None = None) -> dict:
    adapter = ADAPTERS[platform]()
    snaps = load_snapshots(folder)
    log = load_log(folder / "incidents.json", ws)

    state = WatchState()
    by_slot: dict[datetime, dict] = {}
    duplicates = []
    for at, name, text in snaps:
        slot = _slot(at)
        if slot in by_slot:
            duplicates.append(name)     # one reading per scheduled slot
            continue
        obs = adapter.read(text)
        alerts = evaluate(obs, ws, at, state, baseline)
        if audit:
            audit.write(at, obs, alerts)
        by_slot[slot] = {"at": at, "session": obs.session, "verified": verified(obs, ws),
                         "reason": obs.reason, "alerts": alerts}

    start = (log or {}).get("from") or snaps[0][0]
    end = (log or {}).get("to") or snaps[-1][0]
    return score(by_slot, ws, _slot(start + timedelta(minutes=14)), end, log, baseline, duplicates)


def score(by_slot: dict, ws: dict, start: datetime, end: datetime, log: dict | None,
          baseline: dict | None, duplicates: list[str]) -> dict:
    expected, t = [], start
    while t <= end:
        if is_open(ws, t):
            expected.append(t)
        t += CHECK_INTERVAL
    ok = [s for s in expected if s in by_slot and by_slot[s]["verified"]]
    missing = [s for s in expected if s not in by_slot]
    failed = [(s, by_slot[s]["session"], by_slot[s]["reason"]) for s in expected
              if s in by_slot and not by_slot[s]["verified"]]

    in_window = [(r["at"], a) for s, r in sorted(by_slot.items()) if start <= s <= end for a in r["alerts"]]
    rep = {
        "checks": len([s for s in by_slot if start <= s <= end]),
        "scheduled_open_checks": len(expected),
        "verified_open_checks": len(ok),
        "readable_share": len(ok) / len(expected) if expected else 0.0,
        "missing_slots": [s.isoformat() for s in missing],
        "failed_checks": [f"{s.isoformat()} {sess} {why}".strip() for s, sess, why in failed],
        "duplicates": duplicates,
        "alerts": [(at.isoformat(), a.code, a.message, a.fix.action if a.fix else None) for at, a in in_window],
        "ground_truth": log is not None,
    }
    if log is None:
        rep.update(incidents=None, caught_by_next_check=None, caught_late=[], missed=[], unevaluable=[],
                   false_alerts=[])
        return rep

    used: set[int] = set()
    caught, late, missed, unevaluable = [], [], [], []
    for inc in [i for i in log["incidents"] if start - CHECK_INTERVAL <= i["at"] <= end]:
        label = f"{inc['code']} @ {inc['at'].isoformat()}"
        if inc["code"] == "quiet" and not baseline:
            unevaluable.append(label + " (no baseline)")
            continue
        hit = next((k for k, (at, a) in enumerate(in_window)
                    if k not in used and a.code == inc["code"] and at >= inc["at"]), None)
        if hit is None:
            missed.append(label)
            continue
        used.add(hit)
        (caught if in_window[hit][0] <= inc["at"] + CHECK_INTERVAL else late).append(label)

    false_alerts = [f"{a.code} @ {at.isoformat()}" for k, (at, a) in enumerate(in_window)
                    if k not in used and a.code in INCIDENT_CODES]
    rep.update(incidents=len(caught) + len(late) + len(missed) + len(unevaluable),
               caught_by_next_check=len(caught), caught_late=late, missed=missed,
               unevaluable=unevaluable, false_alerts=false_alerts)
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--workspace", default="workspace.json")
    ap.add_argument("--platform", default="wolt", choices=sorted(ADAPTERS))
    ap.add_argument("--baseline", type=Path, help="JSON of expected orders by 'day-hour', e.g. {\"fri-19\": 40}")
    ap.add_argument("--audit", type=Path, help="append every check to this JSON Lines file")
    a = ap.parse_args(argv)

    try:
        ws = json.loads(Path(a.workspace).read_text(encoding="utf-8"))
        baseline = json.loads(a.baseline.read_text(encoding="utf-8")) if a.baseline else None
        rep = replay(a.folder, ws, a.platform, baseline, AuditLog(a.audit) if a.audit else None)
    except (OSError, ValueError, KeyError) as e:
        print(f"replay: bad input: {e}", file=sys.stderr)
        return 2

    for at, code, msg, fix in rep["alerts"]:
        print(f"{at}  {code:<14} {msg}" + (f"  [proposed, needs owner yes: {fix}]" if fix else ""))
    print()
    print(f"scheduled checks in opening hours: {rep['scheduled_open_checks']}  "
          f"verified readings: {rep['verified_open_checks']} ({rep['readable_share']:.0%})  "
          f"missing: {len(rep['missing_slots'])}  failed: {len(rep['failed_checks'])}")
    for f in rep["failed_checks"]:
        print(f"FAILED  {f}")
    if not rep["ground_truth"]:
        print("no staff incident log: recall and false alerts not evaluated")
        return 0
    print(f"incidents caught by next check: {rep['caught_by_next_check']}/{rep['incidents']}  "
          f"late: {len(rep['caught_late'])}  missed: {len(rep['missed'])}  "
          f"not evaluable: {len(rep['unevaluable'])}  false alerts: {len(rep['false_alerts'])}")
    for label, items in (("LATE", rep["caught_late"]), ("MISSED", rep["missed"]),
                         ("N/A", rep["unevaluable"]), ("FALSE", rep["false_alerts"])):
        for m in items:
            print(f"{label:<7} {m}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
