#!/usr/bin/env python3
"""Pre-publish identity and content checks for Meta posts and ads.

Agents read pages as text, not screenshots, and write what they read into a
capture file with one labelled value per line (see docs/capture-format.md).
This script compares that capture with workspace.json and says GO or STOP.
It never clicks anything. GO only means "show the preview to the owner"; the
owner still approves every post, ad and budget.

Usage:
    python3 tools/preflight.py --workspace workspace.json --kind post \
        --ai-generated yes --dest Facebook --dest Instagram capture.txt

Exit code 0 = GO, 1 = STOP (a check failed), 2 = bad input or bad config.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

KINDS = ("post", "ad", "call_ad")
PLATFORMS = ("Facebook", "Instagram", "Messenger", "Threads", "WhatsApp", "Audience Network")
DISCLOSURE = r"(?:AI[- ]generated|Made with AI|AI info)"


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


class ConfigError(ValueError):
    pass


def mask(value: str) -> str:
    """Show only the last four digits of an ID or phone number in output."""
    d = _digits(value)
    return f"…{d[-4:]}" if len(d) > 4 else value


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def _values(text: str, *labels: str) -> list[str]:
    """Every value written as 'Label: value' on a single line.

    Only spaces and tabs are allowed around the colon, so an empty field never
    borrows the next line. An empty field returns ''.
    """
    out = []
    for label in labels:
        pat = rf"^[ \t]*{re.escape(label)}[ \t]*[:：][ \t]*([^\n]*?)[ \t]*$"
        out += re.findall(pat, text, re.M | re.I)
    return out


def _field(text: str, label: str) -> str | None:
    """The first value for a label, '' if empty, None if the label is absent."""
    v = _values(text, label)
    return v[0] if v else None


def _one(text: str, name: str, *labels: str) -> tuple[str | None, Check | None]:
    """Exactly one distinct, non-empty value, or a failed check saying why."""
    vals = _values(text, *labels)
    shown = " / ".join(repr(v) for v in vals)
    if not vals:
        return None, Check(name, False, f"no '{labels[0]}' line in the capture; refusing to guess")
    if any(v == "" for v in vals):
        return None, Check(name, False, f"'{labels[0]}' is empty")
    if len(set(vals)) > 1:
        return None, Check(name, False, f"conflicting values {shown}; the page is ambiguous")
    return vals[0], None


def check_page(text: str, ws: dict) -> Check:
    meta = ws["meta"]
    name, fail = _one(text, "page", "Post to", "Facebook Page", "Page")
    if fail:
        return fail
    if name != meta["page_name"]:
        return Check("page", False, f"active Page is '{name}', expected '{meta['page_name']}'")
    pid, fail = _one(text, "page", "Page ID")
    if fail:
        return fail
    if _digits(pid) != _digits(meta["page_id"]) or not _digits(pid):
        return Check("page", False, f"Page ID {mask(pid)} does not match {mask(meta['page_id'])}")
    return Check("page", True, f"'{name}' ({mask(pid)})")


def check_instagram(text: str, ws: dict) -> Check:
    want = ws["meta"]["instagram_username"].lstrip("@").lower()
    shown, fail = _one(text, "instagram", "Instagram account")
    if fail:
        return fail
    if shown.lstrip("@").lower() != want:
        return Check("instagram", False, f"Instagram account is '{shown}', expected '@{want}'")
    return Check("instagram", True, f"@{want}")


def check_ad_account(text: str, ws: dict) -> Check:
    meta = ws["meta"]
    expected = _digits(meta["ad_account_id"])
    shown, fail = _one(text, "ad_account", "Ad account")
    if fail:
        return fail
    ids = sorted(set(re.findall(r"\d{6,}", shown)))
    if ids != [expected]:
        return Check("ad_account", False,
                     f"ad account line shows ID(s) {[mask(i) for i in ids] or 'none'}, expected exactly {mask(expected)}")
    name = meta.get("ad_account_name")
    if name and not shown.startswith(name):
        return Check("ad_account", False, f"ad account name is '{shown.split('·')[0].strip()}', expected '{name}'")
    return Check("ad_account", True, f"{name or ''} ({mask(expected)})".strip())


def check_phone(text: str, ws: dict) -> Check:
    """Every phone the capture shows (editor field and preview's Dials) must be the restaurant's."""
    expected = _digits(ws["restaurant"]["phone_e164"])
    vals = _values(text, "Phone number", "Dials")
    if not vals:
        return Check("phone", False, "no 'Phone number' or 'Dials' line in the capture")
    if any(not _digits(v) for v in vals):
        return Check("phone", False, "a phone field is empty; Meta can clear it after a media swap")
    wrong = sorted({mask(v) for v in vals if _digits(v) != expected})
    if wrong:
        return Check("phone", False, f"phone shown as {', '.join(wrong)}, expected {mask(expected)}")
    return Check("phone", True, f"{mask(expected)} in {len(vals)} place(s)")


def check_ai_disclosure(text: str, required: bool) -> Check:
    """Read the checkbox from its own line, so a caption can't stand in for it."""
    boxes = re.findall(rf"^[ \t]*\[( |x|X)\][ \t]*{DISCLOSURE}[ \t]*$", text, re.M | re.I)
    if not boxes:
        if required:
            return Check("ai_disclosure", False, "AI disclosure checkbox not found in the capture")
        return Check("ai_disclosure", True, "not required for this media")
    states = {b.lower() == "x" for b in boxes}
    if len(states) > 1:
        return Check("ai_disclosure", False, "the capture shows the disclosure both ticked and unticked")
    ticked = states.pop()
    if required and not ticked:
        return Check("ai_disclosure", False, "AI disclosure is unticked; the media wizard can reset it")
    return Check("ai_disclosure", True, "ticked" if ticked else "unticked (not required)")


def _destination_lines(text: str) -> list[set[str]]:
    """Lines that are a 'Placements:' field or consist only of platform badges."""
    names = {p.lower(): p for p in PLATFORMS}
    out = []
    for line in text.splitlines():
        body = line.strip()
        m = re.match(r"(?i)placements?[ \t]*[:：](.*)$", body)
        if m:
            body = m.group(1)
        elif not body:
            continue
        parts = [p.strip().lower() for p in re.split(r"[,·|]|\s{2,}", body) if p.strip()]
        if parts and all(p in names for p in parts):
            out.append({names[p] for p in parts})
        elif m:
            out.append({"?" + body.strip()})
    return out


def check_destinations(text: str, wanted: list[str]) -> Check:
    lines = _destination_lines(text)
    want = {w.strip() for w in wanted}
    if not lines:
        return Check("destinations", False, "no placements line in the capture")
    if len(lines) > 1:
        return Check("destinations", False, f"{len(lines)} placements lines; the page is ambiguous")
    got = lines[0]
    if got != want:
        missing, extra = sorted(want - got), sorted(got - want)
        parts = ([f"missing {', '.join(missing)}"] if missing else []) + ([f"extra {', '.join(extra)}"] if extra else [])
        return Check("destinations", False, "; ".join(parts))
    return Check("destinations", True, ", ".join(sorted(got)))


def validate_workspace(ws: object, kind: str) -> None:
    need = [("meta", "page_name"), ("meta", "page_id"), ("meta", "instagram_username")]
    if kind in ("ad", "call_ad"):
        need.append(("meta", "ad_account_id"))
    if kind == "call_ad":
        need.append(("restaurant", "phone_e164"))
    if not isinstance(ws, dict):
        raise ConfigError("workspace must be a JSON object")
    for section, key in need:
        v = ws.get(section, {}).get(key) if isinstance(ws.get(section), dict) else None
        if not isinstance(v, str) or not v.strip():
            raise ConfigError(f"workspace is missing {section}.{key}")


def run(text: str, ws: dict, kind: str, ai_generated: bool, destinations: list[str]) -> list[Check]:
    if kind not in KINDS:
        raise ConfigError(f"unknown kind {kind!r}")
    validate_workspace(ws, kind)
    checks = [check_page(text, ws)]
    if "Instagram" in destinations or any("Instagram" in s for s in _destination_lines(text)):
        checks.append(check_instagram(text, ws))
    if kind in ("ad", "call_ad"):
        checks.append(check_ad_account(text, ws))
    if kind == "call_ad":
        checks.append(check_phone(text, ws))
    checks.append(check_ai_disclosure(text, required=ai_generated))
    checks.append(check_destinations(text, destinations))
    return checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("snapshot", help="capture file, or - for stdin")
    ap.add_argument("--workspace", default="workspace.json")
    ap.add_argument("--kind", choices=KINDS, required=True)
    ap.add_argument("--ai-generated", choices=("yes", "no"), required=True,
                    help="was the media made or edited with AI")
    ap.add_argument("--dest", action="append", required=True, choices=PLATFORMS,
                    help="every placement that should be selected; repeat for each")
    ap.add_argument("--json", action="store_true", help="print machine-readable result")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0

    try:
        ws = json.loads(Path(a.workspace).read_text(encoding="utf-8"))
        text = sys.stdin.read() if a.snapshot == "-" else Path(a.snapshot).read_text(encoding="utf-8")
        checks = run(text, ws, a.kind, a.ai_generated == "yes", a.dest)
    except (OSError, json.JSONDecodeError, ConfigError) as e:
        print(f"preflight: bad input: {e}", file=sys.stderr)
        return 2

    ok = all(c.ok for c in checks)
    if a.json:
        print(json.dumps({"ok": ok, "checks": [c.__dict__ for c in checks]}, ensure_ascii=False, indent=2))
    else:
        for c in checks:
            print(f"{'PASS' if c.ok else 'STOP'}  {c.name:<14} {c.detail}")
        print("GO: show the preview to the owner for approval" if ok
              else "STOP: do not publish; fix the failed checks or ask the owner")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
