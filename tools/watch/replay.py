#!/usr/bin/env python3
"""Replay saved dashboard captures through the watch and score it.

Captures are text files named YYYY-MM-DDTHH-MM[_anything].txt in the
restaurant's local time, one per check. incidents.json, written by restaurant
staff and never by the watch, is the ground truth:

    {"from": "2026-11-20T18:00", "to": "2026-11-20T19:15",
     "incidents": [{"at": "2026-11-20T18:10", "code": "items_paused", "item": "Falafel wrap"}]}

A plain list of incidents also works; the window is then first to last capture.

    python3 -m tools.watch.replay tests/fixtures/wolt --workspace workspace.example.json

Time rules (all local time; "within" includes the end point):
- Checks are scheduled every 15 minutes on the quarter hour. The window
  [from, to] must start and end on a quarter hour and covers the scheduled
  slots in opening hours inside it.
- A capture counts for a slot if it was taken within 5 minutes after the slot.
  A later capture still runs (and can alert) but the slot counts as failed.
- An incident's "next check" is the next scheduled slot in opening hours at or
  after it; for an incident near closing that is the first check of the next
  opening. It is "caught" if a matching alert (same code, and the same item if
  staff name one) came from a capture between the incident and 5 minutes after
  that check, or if that check still showed the problem and the owner had
  already been alerted about it before the incident time. A matching alert
  within 60 minutes after the next check is "late"; none is "missed".
- Each alert can credit one incident per item it names, by whichever rule
  applies, so no alert counts twice. On-time matches are made before late
  ones, incidents naming an item before generic ones, and earlier incidents
  first; each takes the earliest unused alert. The result doesn't depend on
  input order or hashing.
- An alert in the window that credits no incident is a false alert.
- Incidents outside [from, to] are not scored. A store_offline or quiet
  incident while the restaurant is closed is not scored either: closed is
  expected.
- Quiet incidents are only scored when the baseline covers the next check's
  hour; otherwise they are "not evaluable" and left out of recall. Quiet
  alerts are once per quiet spell, so log one quiet incident per spell.
- Without a staff log, recall and false alerts are not evaluated.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from .core import (INCIDENT_CODES, AuditLog, WatchState, baseline_expected, closed_between, evaluate, is_open,
                   local_time, validate_baseline, verified)
from .wolt import WoltAdapter

ADAPTERS = {"wolt": WoltAdapter}
CHECK_INTERVAL = timedelta(minutes=15)
GRACE = timedelta(minutes=5)
LATE_LIMIT = timedelta(minutes=60)


def _floor(t: datetime) -> datetime:
    return t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)


def _next_slot(t: datetime) -> datetime:
    f = _floor(t)
    return f if f == t else f + CHECK_INTERVAL


def next_open_check(ws: dict, t: datetime) -> datetime | None:
    s = _next_slot(t)
    for _ in range(8 * 96):
        if is_open(ws, s):
            return s
        s += CHECK_INTERVAL
    return None


def load_snapshots(folder: Path) -> list[tuple[datetime, str, str]]:
    if not folder.is_dir():
        raise FileNotFoundError(f"no such folder: {folder}")
    out = []
    for p in sorted(folder.glob("*.txt")):
        try:
            at = datetime.strptime(p.stem.split("_")[0], "%Y-%m-%dT%H-%M")
        except ValueError:
            raise ValueError(f"capture name must start with YYYY-MM-DDTHH-MM: {p.name}") from None
        out.append((at, p.name, p.read_text(encoding="utf-8")))
    return sorted(out)


def load_log(path: Path, ws: dict) -> dict | None:
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    log = {"incidents": raw} if isinstance(raw, list) else raw
    if not isinstance(log, dict) or not isinstance(log.get("incidents"), list):
        raise ValueError(f"{path.name}: expected a list of incidents or an object with 'incidents'")

    def t(s, where):
        try:
            return local_time(ws, datetime.fromisoformat(s))
        except (TypeError, ValueError):
            raise ValueError(f"{path.name}: {where} is not an ISO date and time") from None

    incidents = []
    for n, i in enumerate(log["incidents"], 1):
        if not isinstance(i, dict) or "at" not in i:
            raise ValueError(f"{path.name}: incident {n} needs 'at'")
        if i.get("code") not in INCIDENT_CODES:
            raise ValueError(f"{path.name}: incident {n} has an unknown code; use one of {INCIDENT_CODES}")
        if "item" in i and (i["code"] != "items_paused" or not isinstance(i["item"], str)):
            raise ValueError(f"{path.name}: incident {n}: 'item' is only for items_paused and must be text")
        incidents.append({**i, "at": t(i["at"], f"incident {n} 'at'")})
    out = {"from": t(log["from"], "'from'") if log.get("from") else None,
           "to": t(log["to"], "'to'") if log.get("to") else None,
           "incidents": sorted(incidents, key=lambda i: i["at"])}
    for k in ("from", "to"):
        if out[k] is not None and out[k] != _floor(out[k]):
            raise ValueError(f"{path.name}: '{k}' must be on a quarter hour")
    if out["from"] and out["to"] and out["from"] > out["to"]:
        raise ValueError(f"{path.name}: 'from' is after 'to'")
    return out


def replay(folder: Path, ws: dict, platform: str = "wolt", baseline: dict | None = None,
           audit: AuditLog | None = None) -> dict:
    baseline = validate_baseline(baseline)
    adapter = ADAPTERS[platform]()
    snaps = load_snapshots(folder)
    log = load_log(folder / "incidents.json", ws)
    if not snaps and not (log and log["from"] and log["to"]):
        raise ValueError(f"no captures in {folder} and no staff-log window to score against")

    state = WatchState()
    # Evidence units: one per alert per item it names (or one, if it names none).
    # Every way of crediting an incident consumes a unit, so no alert counts twice.
    units: list[dict] = []
    told: dict[tuple[str, str | None], int] = {}   # active problem -> unit of the first alert this opening
    last_open: datetime | None = None
    on_time: dict[datetime, dict] = {}
    runs, duplicates, late_runs = [], [], []
    for at, name, text in snaps:
        slot = _floor(at)
        if at - slot <= GRACE and slot in on_time:
            duplicates.append(name)     # one reading per scheduled slot
            continue
        obs = adapter.read(text)
        alerts = evaluate(obs, ws, at, state, baseline)
        if audit:
            audit.write(at, obs, alerts, ws)
        ok = verified(obs, ws)
        run = {"at": at, "verified": ok, "alerts": alerts, "units": [], "known": {},
               "reason": alerts[0].code if not ok and alerts else ""}
        for a in alerts:
            if a.code in INCIDENT_CODES:
                for subject in sorted(a.subjects) or [None]:
                    run["units"].append(len(units))
                    units.append({"at": at, "code": a.code, "subject": subject})
        if ok and is_open(ws, at):
            if last_open is not None and closed_between(ws, last_open, at):
                told = {}               # each opening starts fresh, like the watch itself
            last_open = at
            active = {("items_paused", i) for i in obs.paused_items}
            if obs.store_status in ("offline", "paused"):
                active.add(("store_offline", None))
            if state.quiet_last == at:
                active.add(("quiet", None))
            for u in run["units"]:
                told.setdefault((units[u]["code"], units[u]["subject"]), u)
            told = {k: v for k, v in told.items() if k in active}
            run["known"] = dict(told)
        elif ok:
            told = {}
        runs.append(run)
        if at - slot <= GRACE:
            on_time[slot] = run
        else:
            late_runs.append(name)

    start = (log or {}).get("from") or _floor(snaps[0][0])
    end = (log or {}).get("to") or _floor(snaps[-1][0])
    return score(runs, units, on_time, ws, start, end, log, baseline, duplicates, late_runs)


def score(runs: list[dict], units: list[dict], on_time: dict, ws: dict, start: datetime, end: datetime,
          log: dict | None, baseline: dict | None, duplicates: list[str], late_runs: list[str]) -> dict:
    expected, t = [], start
    while t <= end:
        if is_open(ws, t):
            expected.append(t)
        t += CHECK_INTERVAL
    ok = [s for s in expected if s in on_time and on_time[s]["verified"]]
    missing = [s for s in expected if s not in on_time]
    failed = [(s, on_time[s]["reason"]) for s in expected if s in on_time and not on_time[s]["verified"]]

    window_runs = [r for r in runs if start <= r["at"] <= end + GRACE]
    rep = {
        "window": [start.isoformat(), end.isoformat()],
        "checks": len(window_runs),
        "scheduled_open_checks": len(expected),
        "verified_open_checks": len(ok),
        "readable_share": len(ok) / len(expected) if expected else 0.0,
        "missing_slots": [s.isoformat() for s in missing],
        "failed_checks": [f"{s.isoformat()} {why}" for s, why in failed],
        "duplicates": duplicates,
        "late_runs": late_runs,
        "alerts": [(r["at"].isoformat(), a.code, a.message, a.fix.action if a.fix else None)
                   for r in window_runs for a in r["alerts"]],
        "ground_truth": log is not None,
    }
    if log is None:
        rep.update(incidents=None, caught_by_next_check=None, caught_late=[], missed=[], unevaluable=[],
                   outside_window=0, outside_hours=[], false_alerts=[])
        return rep

    scored, unevaluable, outside_hours = [], [], []
    for inc in log["incidents"]:
        if not start <= inc["at"] <= end:
            continue
        label = f"{inc['code']} @ {inc['at'].isoformat()}" + (f" ({inc['item']})" if "item" in inc else "")
        if inc["code"] in ("store_offline", "quiet") and not is_open(ws, inc["at"]):
            outside_hours.append(label)
            continue
        nxt = next_open_check(ws, inc["at"])
        if inc["code"] == "quiet" and (nxt is None or baseline_expected(baseline, nxt) is None):
            unevaluable.append(label + " (no baseline for that hour)")
            continue
        scored.append((inc, label, nxt))

    used: set[int] = set()

    def fits(inc, u) -> bool:
        return (u not in used and units[u]["code"] == inc["code"]
                and inc.get("item") in (None, units[u]["subject"]))

    def on_time_units(inc, nxt) -> list[int]:
        """Alerts from the incident to the next check, then alerts sent earlier that the next check still shows."""
        direct = [u for u in range(len(units))
                  if fits(inc, u) and inc["at"] <= units[u]["at"] <= min(nxt, end) + GRACE]
        run = on_time.get(nxt)
        earlier = [u for (code, item), u in sorted(run["known"].items(), key=lambda kv: kv[1])
                   if fits(inc, u) and units[u]["at"] < inc["at"]] if run and run["verified"] else []
        return direct + earlier

    def late_units(inc, nxt) -> list[int]:
        return [u for u in range(len(units))
                if fits(inc, u) and nxt + GRACE < units[u]["at"] <= min(nxt + LATE_LIMIT, end + GRACE)]

    # Deterministic order: on-time before late; within each, incidents naming an item before generic
    # ones; then by time and log order. Each incident takes its earliest unused unit.
    order = sorted(range(len(scored)), key=lambda n: ("item" not in scored[n][0], scored[n][0]["at"], n))
    outcome: dict[int, str] = {}
    for kind, candidates in (("caught", on_time_units), ("late", late_units)):
        for n in order:
            inc, _, nxt = scored[n]
            if n in outcome or nxt is None:
                continue
            found = candidates(inc, nxt)
            if found:
                used.add(found[0])
                outcome[n] = kind
    for n in range(len(scored)):
        outcome.setdefault(n, "missed")

    false_alerts = [f"{a.code} @ {r['at'].isoformat()}" for r in window_runs for a in r["alerts"]
                    if a.code in INCIDENT_CODES and not any(
                        u in used for u in r["units"] if units[u]["code"] == a.code)]
    rep.update(incidents=len(scored),
               caught_by_next_check=sum(1 for v in outcome.values() if v == "caught"),
               caught_late=[scored[n][1] for n, v in sorted(outcome.items()) if v == "late"],
               missed=[scored[n][1] for n, v in sorted(outcome.items()) if v == "missed"],
               unevaluable=unevaluable,
               outside_window=sum(1 for i in log["incidents"] if not start <= i["at"] <= end),
               outside_hours=outside_hours,
               false_alerts=false_alerts)
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--workspace", default="workspace.json")
    ap.add_argument("--platform", default="wolt", choices=sorted(ADAPTERS))
    ap.add_argument("--baseline", type=Path, help="JSON of expected orders by 'day-hour', e.g. {\"fri-19\": 40}")
    ap.add_argument("--audit", type=Path, help="append every check to this JSON Lines file (keep it private)")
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
                         ("N/A", rep["unevaluable"]), ("CLOSED", rep["outside_hours"]),
                         ("FALSE", rep["false_alerts"])):
        for m in items:
            print(f"{label:<7} {m}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
