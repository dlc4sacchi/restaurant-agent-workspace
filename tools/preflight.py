#!/usr/bin/env python3
"""Pre-publish identity and content checks for Meta posts and ads.

Agents read pages as text (an accessibility snapshot or document.body.innerText),
not screenshots. This script takes that text and the workspace config and refuses
to continue unless every check passes. It never clicks anything; it only says
"go" or "stop, and here is why".

Usage:
    python3 tools/preflight.py --workspace workspace.json --kind post  snapshot.txt
    python3 tools/preflight.py --workspace workspace.json --kind call_ad snapshot.txt

Exit code 0 = all checks passed, 1 = at least one check failed, 2 = bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

KINDS = ("post", "ad", "call_ad")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _field(text: str, label: str) -> str | None:
    """Return the value after 'Label:' on the same line, if present."""
    m = re.search(rf"^\s*{re.escape(label)}\s*[:：]\s*(.+?)\s*$", text, re.M | re.I)
    return m.group(1) if m else None


def check_page(text: str, ws: dict) -> Check:
    meta = ws["meta"]
    shown = _field(text, "Post to") or _field(text, "Page") or _field(text, "Facebook Page")
    if shown is None:
        return Check("page", False, "no 'Post to' / 'Page' field found in the snapshot; refusing to guess")
    if shown.strip() != meta["page_name"]:
        return Check("page", False, f"active page is '{shown.strip()}', expected '{meta['page_name']}'")
    page_id = _field(text, "Page ID") or _field(text, "asset_id")
    if page_id is not None and _digits(page_id) != _digits(meta["page_id"]):
        return Check("page", False, f"page ID {page_id} does not match {meta['page_id']}")
    return Check("page", True, f"'{shown.strip()}'" + (f" ({page_id})" if page_id else ""))


def check_ad_account(text: str, ws: dict) -> Check:
    expected = _digits(ws["meta"]["ad_account_id"])
    shown = _field(text, "Ad account")
    if shown is None:
        return Check("ad_account", False, "no 'Ad account' field found in the snapshot")
    found = re.findall(r"\d{6,}", shown)
    if expected not in found:
        return Check("ad_account", False, f"ad account shown is '{shown}', expected ID {expected}")
    return Check("ad_account", True, shown)


def check_phone(text: str, ws: dict) -> Check:
    expected = _digits(ws["restaurant"]["phone_e164"])
    shown = _field(text, "Phone number") or _field(text, "Dials")
    if not shown or not _digits(shown):
        return Check("phone", False, "phone number is empty; Meta can clear it after a media swap")
    if _digits(shown) != expected:
        return Check("phone", False, f"phone shown is '{shown}', expected {ws['restaurant']['phone_e164']}")
    return Check("phone", True, shown)


def check_ai_disclosure(text: str, ws: dict, required: bool) -> Check:
    m = re.search(r"\[( |x|X)\]\s*(AI[- ]generated|Made with AI|AI info)", text)
    if m is None:
        if required:
            return Check("ai_disclosure", False, "AI disclosure checkbox not found in the snapshot")
        return Check("ai_disclosure", True, "not required for this asset")
    ticked = m.group(1).lower() == "x"
    if required and not ticked:
        return Check("ai_disclosure", False, "AI disclosure is unticked; the media wizard can reset it")
    return Check("ai_disclosure", True, "ticked" if ticked else "unticked (not required)")


def check_destinations(text: str, wanted: list[str]) -> Check:
    missing = [d for d in wanted if not re.search(rf"\b{re.escape(d)}\b", text, re.I)]
    if missing:
        return Check("destinations", False, f"missing destination badge(s): {', '.join(missing)}")
    return Check("destinations", True, ", ".join(wanted))


def run(text: str, ws: dict, kind: str, ai_generated: bool, destinations: list[str]) -> list[Check]:
    checks = [check_page(text, ws)]
    if kind in ("ad", "call_ad"):
        checks.append(check_ad_account(text, ws))
    if kind == "call_ad":
        checks.append(check_phone(text, ws))
    checks.append(check_ai_disclosure(text, ws, required=ai_generated))
    if destinations:
        checks.append(check_destinations(text, destinations))
    return checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("snapshot", help="page text file, or - for stdin")
    ap.add_argument("--workspace", default="workspace.json")
    ap.add_argument("--kind", choices=KINDS, default="post")
    ap.add_argument("--ai-generated", action="store_true", help="the media was made or edited with AI")
    ap.add_argument("--dest", action="append", default=[], help="required destination badge, e.g. Facebook")
    ap.add_argument("--json", action="store_true", help="print machine-readable result")
    a = ap.parse_args(argv)

    try:
        ws = json.loads(Path(a.workspace).read_text(encoding="utf-8"))
        text = sys.stdin.read() if a.snapshot == "-" else Path(a.snapshot).read_text(encoding="utf-8")
    except (OSError, json.JSONDecodeError) as e:
        print(f"preflight: cannot read input: {e}", file=sys.stderr)
        return 2

    checks = run(text, ws, a.kind, a.ai_generated, a.dest)
    ok = all(c.ok for c in checks)
    if a.json:
        print(json.dumps({"ok": ok, "checks": [c.__dict__ for c in checks]}, ensure_ascii=False, indent=2))
    else:
        for c in checks:
            print(f"{'PASS' if c.ok else 'STOP'}  {c.name:<14} {c.detail}")
        print("GO: show the preview to the owner for approval" if ok else "STOP: do not publish; fix the failed checks or ask the owner")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
