#!/usr/bin/env python3
"""Render docs/demo/demo.gif from the real output of the commands below.

Every line of output in the GIF comes from running the command at render time
in this repo; nothing is typed in by hand. Needs Pillow and a monospace font.

    python3 docs/demo/make_demo.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "demo" / "demo.gif"
W, H, PAD, SIZE = 1280, 500, 28, 16
FONTS = ["/usr/share/fonts/google-noto-vf/NotoSansMono[wght].ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
         "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf"]
BG, FG, DIM, GREEN, RED, AMBER, CYAN = "#14161a", "#d8dee9", "#7b8494", "#8fd18f", "#f08080", "#e5c07b", "#7fc8d8"

STEPS = [
    ("The wrong-page incident, as a synthetic capture: another restaurant's Page is active",
     ["python3", "tools/preflight.py", "--workspace", "workspace.example.json", "--kind", "post",
      "--ai-generated", "yes", "--dest", "Facebook", "--dest", "Instagram", "tests/fixtures/meta/post_wrong_page.txt"]),
    ("The right Page: GO only means the owner sees the preview next",
     ["python3", "tools/preflight.py", "--workspace", "workspace.example.json", "--kind", "post",
      "--ai-generated", "yes", "--dest", "Facebook", "--dest", "Instagram", "tests/fixtures/meta/post_ok.txt"]),
    ("A call ad after a media swap: Meta's wizard unticked the AI disclosure",
     ["python3", "tools/preflight.py", "--workspace", "workspace.example.json", "--kind", "call_ad",
      "--ai-generated", "yes", "--dest", "Facebook", "--dest", "Instagram",
      "tests/fixtures/meta/call_ad_disclosure_reset.txt"]),
    ("A synthetic Friday evening on Wolt, scored against a staff incident log",
     ["python3", "-m", "tools.watch.replay", "tests/fixtures/wolt", "--workspace", "workspace.example.json"]),
    ("The test suite",
     ["python3", "-m", "unittest", "discover", "-s", "tests", "-t", "."]),
]


def font():
    for f in FONTS:
        if Path(f).exists():
            return ImageFont.truetype(f, SIZE)
    sys.exit("no monospace font found; edit FONTS")


F = font()
CW = F.getlength("M")
LH = int(SIZE * 1.45)
COLS = int((W - 2 * PAD) // CW)


def colour(line: str) -> str:
    if line.startswith("$"):
        return CYAN
    if line.startswith("#"):
        return AMBER
    if line.startswith(("STOP", "FAILED", "MISSED", "FALSE")) or "STOP" in line[:6]:
        return RED
    if line.startswith(("PASS", "GO", "OK")) or line.startswith("exit 0"):
        return GREEN
    if line.startswith("exit"):
        return RED
    return FG


def wrap(cmd: list[str]) -> list[str]:
    lines, cur = [], "$"
    for part in cmd:
        if len(cur) + len(part) + 3 > COLS:
            lines.append(cur + " \\")
            cur = "   "
        cur += " " + part
    return lines + [cur]


def frame(lines: list[str], footer: str) -> Image.Image:
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    y = PAD
    for line in lines[-((H - 2 * PAD - LH) // LH):]:
        d.text((PAD, y), line[:COLS], font=F, fill=colour(line))
        y += LH
    d.text((PAD, H - PAD - SIZE), footer, font=F, fill=DIM)
    return im


def run(cmd: list[str]) -> list[str]:
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    out = (p.stdout + p.stderr).rstrip().splitlines()
    if cmd[2] == "unittest":
        out = [l for l in out if l.strip() and not set(l.strip()) <= set(".")][-2:]
    return out + [f"exit {p.returncode}"]


def main() -> None:
    footer = "restaurant-agent-workspace · synthetic captures, offline checks · nothing here clicks, posts or spends"
    frames, durations = [], []

    def add(lines, ms):
        frames.append(frame(lines, footer))
        durations.append(ms)

    title = ["# Restaurant agent workspace: offline checks on synthetic page captures",
             "#",
             "# preflight.py  compares a text capture of a Meta composer or ad preview with workspace.json",
             "# watch/replay  scores a read-only Wolt dashboard watch against a staff incident log",
             "#",
             "# The captures were written for the tests. They are not recordings of a real store."]
    add(title, 4500)
    screen: list[str] = []
    for note, cmd in STEPS:
        screen = [f"# {note}"]
        add(screen, 1400)
        for line in wrap(cmd):
            for i in range(0, len(line) + 1, 12):
                add(screen + [line[:i]], 60)
            screen.append(line)
        out = run(cmd)
        add(screen, 500)
        add(screen + out, 5500 if len(out) > 4 else 4000)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pal = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=32) for f in frames]
    pal[0].save(OUT, save_all=True, append_images=pal[1:], duration=durations, loop=0, optimize=True)
    print(f"{OUT.relative_to(ROOT)}: {len(frames)} frames, {sum(durations) / 1000:.0f} s, "
          f"{OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
