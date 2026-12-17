"""Wolt Merchant adapter: page text in, Observation out.

Reads the text an agent gets from the dashboard (accessibility snapshot or
document.body.innerText). Label strings live in one table so a UI change is a
one-line fix. If the page doesn't look like a signed-in dashboard, the adapter
says so instead of guessing.
"""
from __future__ import annotations

import re

from .core import SESSION_2FA, SESSION_EXPIRED, SESSION_OK, SESSION_UNKNOWN, Observation

LABELS = {
    "login": [r"\bLog in\b.*\bWolt\b", r"Sign in to (?:Wolt )?Merchant", r"Zaloguj się"],
    "twofa": [r"verification code", r"kod weryfikacyjny", r"two-factor"],
    "dashboard": [r"\bOrders today\b", r"\bStore status\b", r"Zamówienia dzisiaj"],
    "store": r"^\s*Venue\s*[:：]\s*(.+?)\s*$",
    "status": r"^\s*Store status\s*[:：]\s*(Online|Offline|Paused|Temporarily closed)\b",
    "orders": r"^\s*Orders today\s*[:：]\s*(\d+)",
    "rating": r"^\s*Rating\s*[:：]\s*(\d+(?:[.,]\d+)?)",
    "paused_header": r"^\s*Unavailable items\s*\(\d+\)\s*$",
}
STATUS = {"online": "online", "offline": "offline", "paused": "paused", "temporarily closed": "offline"}


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.I | re.S) for p in patterns)


class WoltAdapter:
    platform = "wolt"

    def read(self, page_text: str) -> Observation:
        t = page_text
        if _any(LABELS["twofa"], t):
            return Observation(self.platform, None, SESSION_2FA)
        if _any(LABELS["login"], t) and not _any(LABELS["dashboard"], t):
            return Observation(self.platform, None, SESSION_EXPIRED)
        if not _any(LABELS["dashboard"], t):
            return Observation(self.platform, None, SESSION_UNKNOWN)

        store = re.search(LABELS["store"], t, re.M)
        status = re.search(LABELS["status"], t, re.M | re.I)
        orders = re.search(LABELS["orders"], t, re.M)
        rating = re.search(LABELS["rating"], t, re.M)

        paused: list[str] = []
        lines = t.splitlines()
        for i, line in enumerate(lines):
            if re.match(LABELS["paused_header"], line):
                for item in lines[i + 1:]:
                    item = item.strip()
                    if not item.startswith("- "):
                        break
                    paused.append(item[2:].strip())
                break

        return Observation(
            platform=self.platform,
            store_name=store.group(1) if store else None,
            session=SESSION_OK,
            store_status=STATUS.get(status.group(1).lower()) if status else None,
            paused_items=paused,
            orders_today=int(orders.group(1)) if orders else None,
            rating=float(rating.group(1).replace(",", ".")) if rating else None,
        )
