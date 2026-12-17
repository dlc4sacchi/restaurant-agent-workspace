#!/usr/bin/env python3
"""Pre-publish identity and content checks for Meta posts and ads.

Agents read pages as text, not screenshots, and write what they read into a
capture file with a strict format (see docs/capture-format.md). This script
compares that capture with workspace.json and says GO or STOP. It never clicks
anything. GO only means "show the preview to the owner"; the owner still
approves every post, ad and budget.

Output never repeats names, handles or full IDs from the capture: mismatches
are reported by field, with IDs shortened to their last four digits.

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
LABELS = ("Capture", "Post to", "Facebook Page", "Page ID", "Instagram account", "Ad account",
          "Call to action", "Phone number", "Dials", "Caption", "Placements")
HEADERS = ("Create post", "Ad preview", "Ad Centre", "Preview")
DISCLOSURE = r"(?:AI[- ]generated|Made with AI|AI info)"
AD_ONLY = ("Ad account", "Call to action", "Phone number", "Dials")
CALL_ONLY = ("Phone number", "Dials", "Call to action")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


class ConfigError(ValueError):
    pass


def mask(value: str) -> str:
    """Last four digits of an ID or phone number; never the whole value."""
    d = re.sub(r"\D", "", value)
    return f"…{d[-4:]}" if len(d) >= 4 else "…"


def caption_line(text: str) -> str:
    """How a capture writer must store free text: one line, JSON-quoted, newlines escaped."""
    return "Caption: " + json.dumps(text, ensure_ascii=False)


def _label(line: str) -> tuple[str, str] | None:
    m = re.match(r"^[ \t]*([A-Za-z][A-Za-z ]*?)[ \t]*[:：][ \t]*(.*?)[ \t]*$", line)
    if m and m.group(1).lower() in {x.lower() for x in LABELS}:
        canon = next(x for x in LABELS if x.lower() == m.group(1).lower())
        return canon, m.group(2)
    return None


def _badges(line: str) -> set[str] | None:
    names = {p.lower(): p for p in PLATFORMS}
    parts = [p.strip().lower() for p in re.split(r"[,·|]|\s{2,}", line) if p.strip()]
    if parts and all(p in names for p in parts):
        return {names[p] for p in parts}
    return None


def _checkbox(line: str) -> bool | None:
    m = re.match(rf"^[ \t]*\[( |x|X)\][ \t]*{DISCLOSURE}[ \t]*$", line, re.I)
    return None if m is None else m.group(1).lower() == "x"


def parse(text: str) -> tuple[dict[str, list[str]], list[bool], list[set[str]], list[str]]:
    """Split a capture into labelled fields, disclosure boxes, placement lines and format errors."""
    fields: dict[str, list[str]] = {}
    boxes: list[bool] = []
    placements: list[set[str]] = []
    errors: list[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.strip() in HEADERS:
            continue
        lab = _label(line)
        if lab:
            name, value = lab
            if name == "Placements":
                placements.append(_badges(value) or {"?"})
            elif name == "Caption" and not _quoted(value):
                errors.append(f"line {n}: caption must be one JSON-quoted line")
            else:
                fields.setdefault(name, []).append(value)
            continue
        box = _checkbox(line)
        if box is not None:
            boxes.append(box)
            continue
        badges = _badges(line)
        if badges:
            placements.append(badges)
            continue
        errors.append(f"line {n}: not part of the capture format")
    return fields, boxes, placements, errors


def _quoted(value: str) -> bool:
    try:
        return isinstance(json.loads(value), str)
    except ValueError:
        return False


def _field(text: str, label: str) -> str | None:
    """The first value for a label, '' if empty, None if absent. Never reads the next line."""
    v = parse(text)[0].get(label, [])
    return v[0] if v else None


def _one(fields: dict, name: str, *labels: str) -> tuple[str | None, Check | None]:
    """Exactly one line for the field (counting all its labels), with a value."""
    vals = [v for lab in labels for v in fields.get(lab, [])]
    if not vals:
        return None, Check(name, False, f"no '{labels[0]}' line in the capture; refusing to guess")
    if len(vals) > 1:
        return None, Check(name, False, f"'{labels[0]}' appears {len(vals)} times; the page is ambiguous")
    if vals[0] == "":
        return None, Check(name, False, f"'{labels[0]}' is empty")
    return vals[0], None


def check_format(text: str, kind: str, fields: dict, errors: list[str]) -> Check:
    if errors:
        return Check("format", False, f"{errors[0]}" + (f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""))
    repeated = sorted(k for k, v in fields.items() if len(v) > 1 and k not in ("Phone number", "Dials"))
    if repeated:
        return Check("format", False, f"{', '.join(repeated)} appear(s) more than once")
    declared = fields.get("Capture", [])
    if declared != [kind]:
        return Check("format", False, f"capture must declare 'Capture: {kind}' exactly once")
    wrong = [f for f in (AD_ONLY if kind == "post" else CALL_ONLY if kind == "ad" else ()) if f in fields]
    if wrong:
        return Check("format", False, f"a {kind} capture can't contain {', '.join(wrong)}; wrong capture type")
    return Check("format", True, kind)


def check_page(fields: dict, ws: dict) -> Check:
    meta = ws["meta"]
    name, fail = _one(fields, "page", "Post to", "Facebook Page")
    if fail:
        return fail
    if name != meta["page_name"]:
        return Check("page", False, "active Page name does not match workspace.json")
    pid, fail = _one(fields, "page", "Page ID")
    if fail:
        return fail
    if not re.fullmatch(r"\d{5,}", pid):
        return Check("page", False, "Page ID is not a plain number")
    if pid != meta["page_id"]:
        return Check("page", False, f"Page ID {mask(pid)} does not match {mask(meta['page_id'])}")
    return Check("page", True, f"name and ID match ({mask(pid)})")


def check_instagram(fields: dict, ws: dict) -> Check:
    want = ws["meta"]["instagram_username"].lstrip("@").lower()
    shown, fail = _one(fields, "instagram", "Instagram account")
    if fail:
        return fail
    if shown.lower() != "@" + want:
        return Check("instagram", False, "Instagram account does not match workspace.json")
    return Check("instagram", True, "matches")


AD_LINE = re.compile(r"^(?P<name>.+?)(?:[ \t]+\((?P<cur>[A-Z]{3})\))?[ \t]+·[ \t]+(?P<id>\d+)$")


def check_ad_account(fields: dict, ws: dict) -> Check:
    meta = ws["meta"]
    shown, fail = _one(fields, "ad_account", "Ad account")
    if fail:
        return fail
    m = AD_LINE.match(shown)
    if not m or len(re.findall(r"\d{6,}", shown)) != 1:
        return Check("ad_account", False, "ad account line is not 'Name (CUR) · ID' with exactly one ID")
    expected = re.sub(r"\D", "", meta["ad_account_id"])
    if m.group("id") != expected:
        return Check("ad_account", False, f"ad account ID {mask(m.group('id'))} does not match {mask(expected)}")
    if m.group("name") != meta["ad_account_name"]:
        return Check("ad_account", False, "ad account name does not match workspace.json")
    return Check("ad_account", True, f"name and ID match ({mask(expected)})")


def check_call_to_action(fields: dict, ws: dict) -> Check:
    want = ws["meta"].get("call_to_action", "Call now")
    shown, fail = _one(fields, "call_to_action", "Call to action")
    if fail:
        return fail
    if shown != want:
        return Check("call_to_action", False, f"call to action is not '{want}'")
    return Check("call_to_action", True, want)


def check_phone(fields: dict, ws: dict) -> Check:
    """The preview's Dials line is required; every phone shown (editor and preview) must match."""
    expected = re.sub(r"\D", "", ws["restaurant"]["phone_e164"])
    if len(fields.get("Dials", [])) != 1:
        return Check("phone", False, "need exactly one 'Dials' line from the ad preview, not only the editor")
    if len(fields.get("Phone number", [])) > 1:
        return Check("phone", False, "'Phone number' appears more than once; the page is ambiguous")
    vals = fields.get("Phone number", []) + fields.get("Dials", [])
    if any(not re.fullmatch(r"\+?[\d \-]+", v) or len(re.sub(r"\D", "", v)) < 6 for v in vals):
        return Check("phone", False, "a phone field is empty or not a number; Meta can clear it after a media swap")
    wrong = sum(1 for v in vals if re.sub(r"\D", "", v) != expected)
    if wrong:
        return Check("phone", False, f"{wrong} of {len(vals)} phone fields don't match {mask(expected)}")
    return Check("phone", True, f"{mask(expected)} in {len(vals)} place(s)")


def check_ai_disclosure(boxes: list[bool], required: bool) -> Check:
    if not boxes:
        if required:
            return Check("ai_disclosure", False, "AI disclosure checkbox not found in the capture")
        return Check("ai_disclosure", True, "not required for this media")
    if len(boxes) > 1:
        return Check("ai_disclosure", False, f"{len(boxes)} disclosure checkboxes; the page is ambiguous")
    if required and not boxes[0]:
        return Check("ai_disclosure", False, "AI disclosure is unticked; the media wizard can reset it")
    return Check("ai_disclosure", True, "ticked" if boxes[0] else "unticked (not required)")


def check_destinations(placements: list[set[str]], wanted: list[str]) -> Check:
    want = set(wanted)
    if not placements:
        return Check("destinations", False, "no placements line in the capture")
    if len(placements) > 1:
        return Check("destinations", False, f"{len(placements)} placements lines; the page is ambiguous")
    got = placements[0]
    if got != want:
        missing, extra = sorted(want - got), sorted(got - want - {"?"})
        parts = ([f"missing {', '.join(missing)}"] if missing else []) + \
                ([f"extra {', '.join(extra)}"] if extra else []) + (["unknown placement"] if "?" in got else [])
        return Check("destinations", False, "; ".join(parts))
    return Check("destinations", True, ", ".join(sorted(got)))


def validate_workspace(ws: object, kind: str) -> None:
    need = [("meta", "page_name"), ("meta", "page_id"), ("meta", "instagram_username")]
    if kind in ("ad", "call_ad"):
        need += [("meta", "ad_account_id"), ("meta", "ad_account_name")]
    if kind == "call_ad":
        need.append(("restaurant", "phone_e164"))
    if not isinstance(ws, dict):
        raise ConfigError("workspace must be a JSON object")
    for section, key in need:
        sec = ws.get(section)
        v = sec.get(key) if isinstance(sec, dict) else None
        if not isinstance(v, str) or not v.strip():
            raise ConfigError(f"workspace is missing {section}.{key}")
    if kind == "call_ad" and not re.fullmatch(r"\+\d{8,15}", ws["restaurant"]["phone_e164"]):
        raise ConfigError("restaurant.phone_e164 must be a full number like +48123456789")


def run(text: str, ws: dict, kind: str, ai_generated: bool, destinations: list[str]) -> list[Check]:
    if kind not in KINDS:
        raise ConfigError(f"unknown kind {kind!r}")
    unknown = [d for d in destinations if d not in PLATFORMS]
    if unknown or not destinations:
        raise ConfigError("destinations must be one or more of " + ", ".join(PLATFORMS))
    validate_workspace(ws, kind)
    fields, boxes, placements, errors = parse(text)
    checks = [check_format(text, kind, fields, errors), check_page(fields, ws)]
    if "Instagram" in destinations or any("Instagram" in p for p in placements) or "Instagram account" in fields:
        checks.append(check_instagram(fields, ws))
    if kind in ("ad", "call_ad"):
        checks.append(check_ad_account(fields, ws))
    if kind == "call_ad":
        checks.append(check_call_to_action(fields, ws))
        checks.append(check_phone(fields, ws))
    checks.append(check_ai_disclosure(boxes, required=ai_generated))
    checks.append(check_destinations(placements, destinations))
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
    except OSError as e:
        print(f"preflight: can't read {e.filename}", file=sys.stderr)
        return 2
    except (json.JSONDecodeError, ConfigError) as e:
        print(f"preflight: bad input: {e if isinstance(e, ConfigError) else 'workspace is not valid JSON'}",
              file=sys.stderr)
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
