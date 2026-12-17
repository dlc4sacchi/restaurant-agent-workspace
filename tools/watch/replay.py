#!/usr/bin/env python3
"""Replay recorded dashboard snapshots through the watch and score it.

Snapshots are text files named YYYY-MM-DDTHH-MM[_anything].txt, one per check.
An optional incidents.json lists what really happened, written by restaurant
staff, so the watch is scored against a log it didn't produce.

    python3 -m tools.watch.replay tests/fixtures/wolt --workspace workspace.example.json

Prints every alert, then: share of checks that returned a reading, incidents
caught by the next check, missed incidents and false alerts.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from .core import SESSION_OK, AuditLog, evaluate
from .wolt import WoltAdapter

ADAPTERS = {"wolt": WoltAdapter}
CHECK_INTERVAL = timedelta(minutes=15)


def load_snapshots(folder: Path) -> list[tuple[datetime, str]]:
    out = []
    for p in sorted(folder.glob("*.txt")):
        stamp = p.stem.split("_")[0]
        out.append((datetime.strptime(stamp, "%Y-%m-%dT%H-%M"), p.read_text(encoding="utf-8")))
    return out


def replay(folder: Path, ws: dict, platform: str = "wolt", baseline: dict | None = None,
           audit: AuditLog | None = None) -> dict:
    adapter = ADAPTERS[platform]()
    prev = None
    results = []
    for at, text in load_snapshots(folder):
        obs = adapter.read(text)
        alerts = evaluate(obs, ws, at, prev, baseline)
        if audit:
            audit.write(at, obs, alerts)
        results.append({"at": at, "session": obs.session, "alerts": alerts})
        if obs.session == SESSION_OK:
            prev = obs   # compare with the last good reading, not a login screen
    return score(results, folder / "incidents.json")


def score(results: list[dict], incidents_path: Path) -> dict:
    checks = len(results)
    readable = sum(1 for r in results if r["session"] == SESSION_OK)
    incidents = []
    if incidents_path.exists():
        incidents = [{**i, "at": datetime.fromisoformat(i["at"])}
                     for i in json.loads(incidents_path.read_text(encoding="utf-8"))]

    matched_alerts = set()
    caught, missed = [], []
    for inc in incidents:
        hit = None
        for idx, r in enumerate(results):
            if inc["at"] <= r["at"] <= inc["at"] + CHECK_INTERVAL:
                for a in r["alerts"]:
                    if a.code == inc["code"]:
                        hit = (idx, a.code)
                        break
            if hit:
                break
        (caught if hit else missed).append(inc)
        if hit:
            matched_alerts.add(hit)

    false_alerts = [(r["at"], a.code) for idx, r in enumerate(results) for a in r["alerts"]
                    if a.severity == "action" and (idx, a.code) not in matched_alerts
                    and a.code not in ("login_expired", "needs_2fa")]
    return {
        "checks": checks,
        "readable_share": readable / checks if checks else 0.0,
        "incidents": len(incidents),
        "caught_by_next_check": len(caught),
        "missed": [m["code"] + " @ " + m["at"].isoformat() for m in missed],
        "false_alerts": [f"{c} @ {t.isoformat()}" for t, c in false_alerts],
        "alerts": [(r["at"].isoformat(), a.code, a.message, a.fix.action if a.fix else None)
                   for r in results for a in r["alerts"]],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--workspace", default="workspace.json")
    ap.add_argument("--platform", default="wolt", choices=sorted(ADAPTERS))
    ap.add_argument("--baseline", type=Path, help="JSON of expected orders by 'day-hour', e.g. {\"fri-19\": 40}")
    ap.add_argument("--audit", type=Path, help="append every check to this JSON Lines file")
    a = ap.parse_args(argv)

    ws = json.loads(Path(a.workspace).read_text(encoding="utf-8"))
    baseline = json.loads(a.baseline.read_text(encoding="utf-8")) if a.baseline else None
    rep = replay(a.folder, ws, a.platform, baseline, AuditLog(a.audit) if a.audit else None)

    for at, code, msg, fix in rep["alerts"]:
        print(f"{at}  {code:<14} {msg}" + (f"  [proposed, needs owner yes: {fix}]" if fix else ""))
    print()
    print(f"checks: {rep['checks']}  readable: {rep['readable_share']:.0%}  "
          f"incidents caught by next check: {rep['caught_by_next_check']}/{rep['incidents']}  "
          f"false alerts: {len(rep['false_alerts'])}")
    for m in rep["missed"]:
        print(f"MISSED  {m}")
    for f in rep["false_alerts"]:
        print(f"FALSE   {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
