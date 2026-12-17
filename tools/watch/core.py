"""Platform-neutral part of the delivery watch: observations, rules, alerts, audit log.

An adapter turns one dashboard reading (page text) into an Observation.
Everything after that (rules, alerts, proposed fixes, logging) is shared, so a
second platform only needs a new adapter. Nothing here clicks or changes a
store; fixes are proposals that need the owner's yes.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

SESSION_OK, SESSION_EXPIRED, SESSION_2FA, SESSION_UNKNOWN = "ok", "expired", "2fa", "unknown"

# Alerts about the restaurant (scored against the staff log) versus alerts
# about the watch itself (a failed check, scored as reliability).
INCIDENT_CODES = ("store_offline", "items_paused", "quiet")
CHECK_FAILURE_CODES = ("login_expired", "needs_2fa", "unreadable", "wrong_store")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
QUIET_MIN_EXPECTED = 5      # below this many usual orders, "quiet" isn't meaningful
QUIET_SHARE = 0.3           # quiet = fewer than 30% of the usual orders by this hour
QUIET_EPISODE_GAP = timedelta(hours=3)   # a quiet reading this long after the last one is a new spell


@dataclass
class Observation:
    platform: str
    store_name: str | None
    session: str
    store_id: str | None = None
    store_status: str | None = None      # "online" | "offline" | "paused"
    paused_items: list[str] = field(default_factory=list)
    orders_today: int | None = None
    rating: float | None = None
    reason: str = ""                      # reason code when a reading isn't usable


@dataclass
class ProposedFix:
    action: str
    target: str
    requires_owner_yes: bool = True     # every fix is dry-run until the owner approves


@dataclass
class Alert:
    severity: str                        # "action" | "info"
    code: str
    message: str
    fix: ProposedFix | None = None
    subjects: list[str] = field(default_factory=list)   # e.g. the items that were paused


@dataclass
class WatchState:
    """What the owner has already been told, so one problem is one alert."""
    alerted_items: set[str] = field(default_factory=set)
    offline_alerted: bool = False
    quiet_last: datetime | None = None   # last quiet reading in the current spell
    last_at: datetime | None = None      # last verified reading, to notice a night in between

    def reset(self) -> None:
        self.alerted_items, self.offline_alerted, self.quiet_last = set(), False, None


class Adapter(Protocol):
    platform: str

    def read(self, page_text: str) -> Observation: ...


def local_time(ws: dict, now: datetime) -> datetime:
    """Naive local time in the restaurant's timezone. Naive input is taken as local already."""
    if now.tzinfo is None:
        return now
    tz = ZoneInfo(ws.get("restaurant", {}).get("timezone", "UTC"))
    return now.astimezone(tz).replace(tzinfo=None)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def is_open(ws: dict, now: datetime) -> bool:
    """Opening hours per weekday; an end at or before the start runs past midnight."""
    now = local_time(ws, now)
    hours = ws.get("opening_hours", {})
    t = now.hour * 60 + now.minute
    today = DAYS[now.weekday()]
    yesterday = DAYS[(now.weekday() - 1) % 7]
    if hours.get(today):
        start, end = (_minutes(x) for x in hours[today])
        if end > start and start <= t < end:
            return True
        if end <= start and t >= start:
            return True
    if hours.get(yesterday):
        start, end = (_minutes(x) for x in hours[yesterday])
        if end <= start and t < end:
            return True
    return False


def validate_baseline(baseline: object) -> dict[str, float] | None:
    """Expected orders by 'day-hour' (e.g. 'fri-19'). Raises ValueError on anything else."""
    if baseline is None:
        return None
    if not isinstance(baseline, dict):
        raise ValueError("baseline must be an object of 'day-hour': number")
    for k, v in baseline.items():
        day, _, hour = str(k).partition("-")
        if day not in DAYS or len(hour) != 2 or not hour.isdigit() or not 0 <= int(hour) <= 23:
            raise ValueError(f"baseline key {k!r} is not like 'fri-19' (two-digit hour)")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ValueError(f"baseline value for {k!r} must be a finite, non-negative number")
    return baseline


def baseline_expected(baseline: dict | None, at: datetime) -> float | None:
    """The usual order count for this weekday and hour, or None if quiet can't be judged.

    One function for both the rule and the scorer, so they agree on when a
    quiet spell is evaluable.
    """
    if not baseline:
        return None
    expected = baseline.get(f"{DAYS[at.weekday()]}-{at.hour:02d}")
    return expected if expected is not None and expected >= QUIET_MIN_EXPECTED else None


def closed_between(ws: dict, a: datetime, b: datetime) -> bool:
    """True if the restaurant was closed at some quarter hour between two readings."""
    if b - a > timedelta(days=1):
        return True
    t = a.replace(second=0, microsecond=0) + timedelta(minutes=15 - a.minute % 15)
    while t < b:
        if not is_open(ws, t):
            return True
        t += timedelta(minutes=15)
    return False


def verified(obs: Observation, ws: dict) -> bool:
    """A signed-in reading of the right store, by name and stable ID."""
    want = ws["delivery"][obs.platform]
    return (obs.session == SESSION_OK and obs.store_name == want["store_name"]
            and obs.store_id == want["store_id"])


def evaluate(obs: Observation, ws: dict, now: datetime, state: WatchState | None = None,
             baseline: dict | None = None) -> list[Alert]:
    """Turn one observation into alerts. Never acts; only proposes.

    Pass the same WatchState on every check so a continuing outage or quiet
    spell is reported once within a day. Each opening starts fresh: the first
    open check after a closed period reports everything still wrong, even if
    it was reported the day before. Without a state each call stands alone.
    """
    state = state if state is not None else WatchState()
    want = ws["delivery"][obs.platform]
    now = local_time(ws, now)

    # 1. Identity and session first: never read a stale or wrong screen.
    if obs.session == SESSION_EXPIRED:
        return [Alert("action", "login_expired",
                      f"{obs.platform}: signed out. Checks are paused until the owner signs in again.")]
    if obs.session == SESSION_2FA:
        return [Alert("action", "needs_2fa",
                      f"{obs.platform}: asking for a verification code. Only the owner can enter it.")]
    if obs.session != SESSION_OK:
        return [Alert("action", "unreadable",
                      f"{obs.platform}: page not usable ({obs.reason or 'no reason'}); not guessing.")]
    if not verified(obs, ws):
        return [Alert("action", "wrong_store",
                      f"{obs.platform}: dashboard is not this restaurant's store (name or ID differs). Stopped.")]

    alerts: list[Alert] = []
    open_now = is_open(ws, now)
    paused = set(obs.paused_items)
    if not open_now or (state.last_at is not None and closed_between(ws, state.last_at, now)):
        state.reset()
    state.last_at = now
    if not open_now:
        return alerts                   # closed: offline and paused items are expected

    # 2. Store offline or paused during opening hours: once per outage, then a recovery note.
    down = obs.store_status in ("offline", "paused")
    if down and not state.offline_alerted:
        alerts.append(Alert("action", "store_offline",
                            f"{obs.platform}: store is {obs.store_status} during opening hours.",
                            ProposedFix("set_store_online", want["store_name"])))
        state.offline_alerted = True
    elif not down and state.offline_alerted:
        alerts.append(Alert("info", "back_online", f"{obs.platform}: store is online again."))
        state.offline_alerted = False

    # 3. Paused items: alert each item once a day, including ones paused before opening.
    newly = sorted(paused - state.alerted_items)
    if newly:
        alerts.append(Alert("action", "items_paused",
                            f"{obs.platform}: unavailable: {', '.join(newly)}.",
                            ProposedFix("unpause_items", ", ".join(newly)), subjects=newly))
    state.alerted_items = paused        # an item that comes back and is paused again alerts again

    # 4. Quiet compared with what is normal for this weekday and hour: once per quiet spell.
    #    A spell ends with a normal reading, at closing time, or after a long gap.
    expected = baseline_expected(baseline, now)
    if expected is not None and obs.orders_today is not None:
        quiet = obs.orders_today < QUIET_SHARE * expected
        if quiet and (state.quiet_last is None or now - state.quiet_last > QUIET_EPISODE_GAP):
            alerts.append(Alert("info", "quiet",
                                f"{obs.platform}: {obs.orders_today} orders so far, usually about {expected:g} by now."))
        state.quiet_last = now if quiet else None
    return alerts


class AuditLog:
    """Append-only JSON Lines log of every check, including failed ones.

    A rejected reading (signed out, unreadable, another store) is logged as a
    reason code only, so another venue's data never lands in this log. Verified
    readings keep operational data, so keep the log private (it's gitignored).
    """

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, at: datetime, obs: Observation, alerts: list[Alert], ws: dict | None = None) -> None:
        ok = ws is not None and verified(obs, ws)
        rec: dict = {"at": at.isoformat(), "platform": obs.platform, "verified": ok,
                     "alerts": [a.code for a in alerts]}
        if ok:
            o = asdict(obs)
            o["store_id"] = "…" + (obs.store_id or "")[-4:]
            rec["observation"] = o
            rec["fixes"] = [asdict(a.fix) for a in alerts if a.fix]
        else:
            rec["reason"] = obs.reason or (alerts[0].code if alerts else "not_verified")
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
