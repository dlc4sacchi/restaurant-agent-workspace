"""Wolt Merchant adapter: page text in, Observation out.

Reads the capture an agent writes from the dashboard (see docs/capture-format.md).
Label strings live in one table so a UI change is a one-line fix. A reading is
only "ok" with positive evidence of a complete, signed-in dashboard: the
header once, exactly one line for each required field, a recognised status, a
numeric order count, a rating from 0 to 5 if shown, and one unavailable-items
list whose length matches its header. Every line must be one of those; a
"Loading…" line, a half-shown verification prompt or a stray list item makes
the reading unusable. Unusable readings get a reason code that never repeats
the page's own text.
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
}
# label -> (line prefix, value pattern, required)
FIELDS = {
    "store": (r"Venue", r"(.+)", True),
    "store_id": (r"Venue ID", r"(\S+)", True),
    "status": (r"Store status", r"(.+)", True),
    "orders": (r"Orders today", r"(\d+)", True),
    "rating": (r"Rating", r"(\d+(?:[.,]\d+)?)", False),
}
PAUSED_HEADER = r"^[ \t]*Unavailable items\b"
PAUSED_COUNT = r"^[ \t]*Unavailable items[ \t]*\((\d+)\)[ \t]*$"
STATUS = {"online": "online", "offline": "offline", "paused": "paused", "temporarily closed": "offline"}


def _has(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.M | re.I) for p in patterns)


class WoltAdapter:
    platform = "wolt"

    def _unknown(self, reason: str) -> Observation:
        return Observation(self.platform, None, SESSION_UNKNOWN, reason=reason)

    @staticmethod
    def _list_items(lines: list[str]):
        for i, ln in enumerate(lines):
            if re.match(PAUSED_HEADER, ln, re.I):
                for item in lines[i + 1:]:
                    if not item.strip().startswith("- "):
                        break
                    yield item

    def read(self, page_text: str) -> Observation:
        t = page_text
        # A login form anywhere means the session is gone, even if an old dashboard is still in the text.
        if _has(LABELS["login"], t):
            return Observation(self.platform, None, SESSION_EXPIRED, reason="login_form")
        if _has(LABELS["twofa_prompt"], t) and re.search(LABELS["twofa_submit"], t, re.M | re.I):
            return Observation(self.platform, None, SESSION_2FA, reason="2fa_form")
        if _has(LABELS["twofa_prompt"], t):
            return self._unknown("partial_2fa")
        headers = len(re.findall(LABELS["header"], t, re.M))
        if headers != 1:
            return self._unknown("no_header" if not headers else "duplicate_header")

        lines = t.splitlines()
        field_line = re.compile(rf"^[ \t]*({'|'.join(l for l, _, _ in FIELDS.values())})[ \t]*[:：]", re.I)
        in_list = False
        for ln in lines:
            if re.match(PAUSED_HEADER, ln, re.I):
                in_list = True
            elif in_list and ln.strip().startswith("- "):
                continue
            elif not ln.strip():
                in_list = False
            elif re.match(LABELS["header"], ln) or field_line.match(ln):
                in_list = False
            else:
                return self._unknown("unexpected_line")
        if sum(1 for ln in lines if ln.strip().startswith("- ")) != sum(
                1 for _ in self._list_items(lines)):
            return self._unknown("stray_list_item")

        values: dict[str, str | None] = {}
        for key, (label, pattern, required) in FIELDS.items():
            hits = [ln for ln in lines if re.match(rf"^[ \t]*{label}[ \t]*[:：]", ln, re.I)]
            if len(hits) > 1:
                return self._unknown(f"duplicate_{key}")
            if not hits:
                if required:
                    return self._unknown(f"missing_{key}")
                values[key] = None
                continue
            m = re.match(rf"^[ \t]*{label}[ \t]*[:：][ \t]*{pattern}[ \t]*$", hits[0], re.I)
            if not m:
                return self._unknown(f"malformed_{key}")
            values[key] = m.group(1).strip()

        if values["rating"] is not None and not 0 <= float(values["rating"].replace(",", ".")) <= 5:
            return self._unknown("malformed_rating")
        status = STATUS.get(values["status"].lower())
        if status is None:
            return self._unknown("unrecognised_status")

        headers = [i for i, ln in enumerate(lines) if re.match(PAUSED_HEADER, ln, re.I)]
        if len(headers) != 1:
            return self._unknown("missing_unavailable_items" if not headers else "duplicate_unavailable_items")
        count = re.match(PAUSED_COUNT, lines[headers[0]], re.I)
        if not count:
            return self._unknown("malformed_unavailable_items")
        paused: list[str] = []
        for item in lines[headers[0] + 1:]:
            item = item.strip()
            if not item.startswith("- "):
                break
            paused.append(item[2:].strip())
        if len(paused) != int(count.group(1)) or len(set(paused)) != len(paused):
            return self._unknown("unavailable_items_incomplete")

        return Observation(
            platform=self.platform,
            store_name=values["store"],
            store_id=values["store_id"],
            session=SESSION_OK,
            store_status=status,
            paused_items=paused,
            orders_today=int(values["orders"]),
            rating=float(values["rating"].replace(",", ".")) if values["rating"] else None,
        )
