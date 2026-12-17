"""Platform-neutral part of the delivery watch: observations, rules, alerts, audit log.

An adapter turns one dashboard reading (page text) into an Observation.
Everything after that (rules, alerts, proposed fixes, logging) is shared, so a
second platform only needs a new adapter.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

SESSION_OK, SESSION_EXPIRED, SESSION_2FA, SESSION_UNKNOWN = "ok", "expired", "2fa", "unknown"


@dataclass
class Observation:
    platform: str
    store_name: str | None
    session: str
    store_status: str | None = None      # "online" | "offline" | "paused"
    paused_items: list[str] = field(default_factory=list)
    orders_today: int | None = None
    rating: float | None = None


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


class Adapter(Protocol):
    platform: str

    def read(self, page_text: str) -> Observation: ...


def is_open(ws: dict, now: datetime) -> bool:
    day = now.strftime("%a").lower()[:3]
    hours = ws.get("opening_hours", {}).get(day)
    if not hours:
        return False
    start, end = hours
    return start <= now.strftime("%H:%M") < end


def evaluate(obs: Observation, ws: dict, now: datetime, prev: Observation | None,
             baseline: dict | None = None) -> list[Alert]:
    """Turn one observation into alerts. Never acts; only proposes."""
    expected_store = ws["delivery"][obs.platform]["store_name"]

    # 1. Never read a stale or wrong screen.
    if obs.session == SESSION_EXPIRED:
        return [Alert("action", "login_expired",
                      f"{obs.platform}: signed out. Checks are paused until the owner signs in again.")]
    if obs.session == SESSION_2FA:
        return [Alert("action", "needs_2fa",
                      f"{obs.platform}: asking for a verification code. Only the owner can enter it.")]
    if obs.session != SESSION_OK:
        return [Alert("action", "unreadable", f"{obs.platform}: page not recognised; not guessing.")]
    if obs.store_name != expected_store:
        return [Alert("action", "wrong_store",
                      f"{obs.platform}: dashboard shows '{obs.store_name}', expected '{expected_store}'. Stopped.")]

    alerts: list[Alert] = []
    open_now = is_open(ws, now)

    # 2. Store offline or paused while it should be open.
    if open_now and obs.store_status in ("offline", "paused"):
        alerts.append(Alert("action", "store_offline",
                            f"{obs.platform}: store is {obs.store_status} during opening hours.",
                            ProposedFix("set_store_online", expected_store)))

    # 3. Newly paused items (only alert on change, so a long-paused item doesn't repeat).
    before = set(prev.paused_items) if prev and prev.session == SESSION_OK else set()
    newly = [i for i in obs.paused_items if i not in before]
    if open_now and newly:
        alerts.append(Alert("action", "items_paused",
                            f"{obs.platform}: newly unavailable: {', '.join(newly)}.",
                            ProposedFix("unpause_items", ", ".join(newly))))

    # 4. Quiet compared with what is normal for this weekday and hour.
    if open_now and baseline and obs.orders_today is not None:
        key = f"{now.strftime('%a').lower()[:3]}-{now.hour:02d}"
        expected = baseline.get(key)
        if expected is not None and expected >= 5 and obs.orders_today < 0.3 * expected:
            alerts.append(Alert("info", "quiet",
                                f"{obs.platform}: {obs.orders_today} orders so far, usually about {expected} by now."))
    return alerts


class AuditLog:
    """Append-only JSON Lines log: every check is recorded, including failed ones."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, at: datetime, obs: Observation, alerts: list[Alert]) -> None:
        rec = {"at": at.isoformat(), "observation": asdict(obs),
               "alerts": [asdict(a) for a in alerts]}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
