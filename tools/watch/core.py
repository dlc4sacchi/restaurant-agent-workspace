"""Platform-neutral part of the delivery watch: observations, rules, alerts, audit log.

An adapter turns one dashboard reading (page text) into an Observation.
Everything after that (rules, alerts, proposed fixes, logging) is shared, so a
second platform only needs a new adapter. Nothing here clicks or changes a
store; fixes are proposals that need the owner's yes.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

SESSION_OK, SESSION_EXPIRED, SESSION_2FA, SESSION_UNKNOWN = "ok", "expired", "2fa", "unknown"

# Alerts about the restaurant (scored against the staff log) versus alerts
# about the watch itself (a failed check, scored as reliability).
INCIDENT_CODES = ("store_offline", "items_paused", "quiet")
CHECK_FAILURE_CODES = ("login_expired", "needs_2fa", "unreadable", "wrong_store")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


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
    reason: str = ""                      # why a reading was not usable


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


@dataclass
class WatchState:
    """What the owner has already been told, so one outage is one alert."""
    alerted_items: set[str] = field(default_factory=set)
    offline_alerted: bool = False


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


def verified(obs: Observation, ws: dict) -> bool:
    """A signed-in reading of the right store, by name and stable ID."""
    want = ws["delivery"][obs.platform]
    return (obs.session == SESSION_OK and obs.store_name == want["store_name"]
            and obs.store_id == want["store_id"])


def evaluate(obs: Observation, ws: dict, now: datetime, state: WatchState | None = None,
             baseline: dict | None = None) -> list[Alert]:
    """Turn one observation into alerts. Never acts; only proposes.

    Pass the same WatchState on every check so a continuing outage isn't
    re-alerted and a problem that started before opening is raised at the
    first open check. Without a state each call stands alone.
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
                      f"{obs.platform}: page not recognised ({obs.reason or 'no detail'}); not guessing.")]
    if not verified(obs, ws):
        return [Alert("action", "wrong_store",
                      f"{obs.platform}: dashboard is not '{want['store_name']}' with the expected store ID. Stopped.")]

    alerts: list[Alert] = []
    open_now = is_open(ws, now)
    paused = set(obs.paused_items)

    # 2. Store offline or paused during opening hours: once per outage, then a recovery note.
    down = obs.store_status in ("offline", "paused")
    if open_now and down and not state.offline_alerted:
        alerts.append(Alert("action", "store_offline",
                            f"{obs.platform}: store is {obs.store_status} during opening hours.",
                            ProposedFix("set_store_online", want["store_name"])))
        state.offline_alerted = True
    elif open_now and not down and state.offline_alerted:
        alerts.append(Alert("info", "back_online", f"{obs.platform}: store is online again."))
        state.offline_alerted = False
    elif not open_now:
        state.offline_alerted = False   # closed is expected; re-check at the next open slot

    # 3. Paused items: alert each item once, including ones paused before opening.
    if open_now:
        newly = sorted(paused - state.alerted_items)
        if newly:
            alerts.append(Alert("action", "items_paused",
                                f"{obs.platform}: unavailable: {', '.join(newly)}.",
                                ProposedFix("unpause_items", ", ".join(newly))))
        state.alerted_items = paused
    else:
        state.alerted_items &= paused   # an item unpaused overnight can alert again

    # 4. Quiet compared with what is normal for this weekday and hour.
    if open_now and baseline and obs.orders_today is not None:
        key = f"{DAYS[now.weekday()]}-{now.hour:02d}"
        expected = baseline.get(key)
        if expected is not None and expected >= 5 and obs.orders_today < 0.3 * expected:
            alerts.append(Alert("info", "quiet",
                                f"{obs.platform}: {obs.orders_today} orders so far, usually about {expected} by now."))
    return alerts


def _redact(obs: Observation) -> dict:
    d = asdict(obs)
    if d.get("store_id"):
        d["store_id"] = "…" + d["store_id"][-4:]
    d["paused_items"] = sorted(d["paused_items"])
    return d


class AuditLog:
    """Append-only JSON Lines log: every check is recorded, including failed ones.

    Store IDs are shortened so the log can be shared for debugging.
    """

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, at: datetime, obs: Observation, alerts: list[Alert]) -> None:
        rec = {"at": at.isoformat(), "observation": _redact(obs),
               "alerts": [asdict(a) for a in alerts]}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

