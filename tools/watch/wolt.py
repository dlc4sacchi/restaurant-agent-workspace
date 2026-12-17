"""Wolt Merchant adapter: page text in, Observation out.

Reads the capture an agent writes from the dashboard (see docs/capture-format.md).
Label strings live in one table so a UI change is a one-line fix. A reading is
only "ok" with positive evidence of a complete, signed-in dashboard: header,
venue name and ID, a recognised status, an order count and an unavailable-items
list whose length matches its header. Anything else is reported as not usable,
with the reason, instead of guessed.
"""
from __future__ import annotations

import re

from .core import SESSION_2FA, SESSION_EXPIRED, SESSION_OK, SESSION_UNKNOWN, Observation

LABELS = {
    "header": r"^[ \t]*Wolt Merchant[ \t]*$",
    "login": [r"^[ \t]*Log in to Wolt( Merchant)?[ \t]*$", r"^[ \t]*Sign in to (?:Wolt )?Merchant[ \t]*$",
              r"^[ \t]*Zaloguj się[ \t]*$"],
    # A 2FA screen is a prompt plus a submit button, not any mention of "verification code".
    "twofa_prompt": [r"^[ \t]*Enter the verification code\b", r"^[ \t]*Wpisz kod weryfikacyjny\b"],
    "twofa_submit": r"^[ \t]*(Verify|Zweryfikuj)[ \t]*$",
    "store": r"^[ \t]*Venue[ \t]*[:：][ \t]*(.+?)[ \t]*$",
    "store_id": r"^[ \t]*Venue ID[ \t]*[:：][ \t]*(\S+)[ \t]*$",
    "status": r"^[ \t]*Store status[ \t]*[:：][ \t]*(.+?)[ \t]*$",
    "orders": r"^[ \t]*Orders today[ \t]*[:：][ \t]*(\d+)[ \t]*$",
    "rating": r"^[ \t]*Rating[ \t]*[:：][ \t]*(\d+(?:[.,]\d+)?)[ \t]*$",
    "paused_header": r"^[ \t]*Unavailable items[ \t]*\((\d+)\)[ \t]*$",
}
STATUS = {"online": "online", "offline": "offline", "paused": "paused", "temporarily closed": "offline"}


def _all(pattern: str, text: str) -> list[str]:
    return re.findall(pattern, text, re.M | re.I)


def _has(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.M | re.I) for p in patterns)


class WoltAdapter:
    platform = "wolt"

    def _unknown(self, reason: str) -> Observation:
        return Observation(self.platform, None, SESSION_UNKNOWN, reason=reason)

    def read(self, page_text: str) -> Observation:
        t = page_text
        # A login form anywhere means the session is gone, even if an old dashboard is still in the text.
        if _has(LABELS["login"], t):
            return Observation(self.platform, None, SESSION_EXPIRED, reason="login form present")
        if _has(LABELS["twofa_prompt"], t) and re.search(LABELS["twofa_submit"], t, re.M | re.I):
            return Observation(self.platform, None, SESSION_2FA, reason="verification code form")
        if not re.search(LABELS["header"], t, re.M):
            return self._unknown("no Wolt Merchant header")

        fields = {k: _all(LABELS[k], t) for k in ("store", "store_id", "status", "orders", "rating", "paused_header")}
        for key in ("store", "store_id", "status", "orders", "paused_header"):
            if not fields[key]:
                return self._unknown(f"missing {key}")
            if len(set(fields[key])) > 1:
                return self._unknown(f"conflicting {key} values")
        status = STATUS.get(fields["status"][0].lower())
        if status is None:
            return self._unknown(f"unrecognised store status '{fields['status'][0]}'")

        paused: list[str] = []
        lines = t.splitlines()
        start = next(i for i, line in enumerate(lines) if re.match(LABELS["paused_header"], line, re.I))
        for item in lines[start + 1:]:
            item = item.strip()
            if not item.startswith("- "):
                break
            paused.append(item[2:].strip())
        if len(paused) != int(fields["paused_header"][0]):
            return self._unknown("unavailable-items list is truncated or still loading")

        return Observation(
            platform=self.platform,
            store_name=fields["store"][0],
            store_id=fields["store_id"][0],
            session=SESSION_OK,
            store_status=status,
            paused_items=paused,
            orders_today=int(fields["orders"][0]),
            rating=float(fields["rating"][0].replace(",", ".")) if fields["rating"] else None,
        )
