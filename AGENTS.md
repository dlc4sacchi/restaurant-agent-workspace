# Example Kebab (`example-kebab`)

Instructions for every agent working in this workspace. `workspace.json` holds the exact identities; this file holds the rules.

## Folder structure

- `brandkit/` — Read [the brand guide](brandkit/README.md) before designing anything. Image models only make text-free photo plates; every word on a menu or post is set by a template, never generated.
- `final/` — Approved, live work only.
  - `final/social/posts.json` and `final/social/videos.json` track what was published, where and when.
  - Published files are named by their real publication time in the restaurant's time zone: `YYYY-MM-DD_HH-mm-ss.<ext>`, or a folder of `01.<ext>`, `02.<ext>` for carousels.
- `prices/` — `offline.json` (in store) and `online.json` (delivery apps), in the restaurant's currency.
- `browser/` — `sites.md` (exact URLs) and `learnings.md` (dated traps).
- `skills/` — Project skills, symlinked into `.agents/skills`, `.claude/skills`, `.codex/skills`, `.cursor/skills` and `.opencode/skills`.
- `temp/` — All drafts, experiments and scratch output. Delete scratch once the final version is approved.

Keep the root clean: no new top-level folders or loose files. Name files in lowercase kebab-case.

## Identity rules

The same Facebook login manages the Pages of other restaurants. That is how a post once landed on the wrong restaurant's Page.

- **This workspace's Page is the only Page an agent may act on.** Its name, Page ID, Instagram account and ad account are in `workspace.json`. Never open, select, switch to, post, comment, reply, message or edit as any other Page. If a task seems to need another Page, stop and ask.
- **Verify the active Page before any interaction, and again immediately before** publishing, scheduling, replying, commenting, messaging or editing. In the composer, the "Post to" field must read this restaurant's name.
- Open Business Suite with the Page's `asset_id` in the URL so the Page is pinned. Check again after every redirect.
- For ads, verify the **ad account** and the **Page and Instagram identity on the ad** separately. An object ID can belong to another account even when the account filter looks right.
- Run `python3 tools/preflight.py` on a capture of the page text before showing a preview to the owner. If it says STOP, don't publish. A GO is not approval.
- If a task is for a different restaurant, stop and route it to that restaurant's own workspace.

## Approval

- **No approval needed:** reading, checking, reporting, preparing drafts in `temp/`.
- **Owner's explicit yes needed:** publishing, scheduling, replying, commenting, messaging, creating or editing posts and ads, budget or delivery changes, price, menu and opening-hours changes. Name the restaurant, the exact target, the change, the spend and the timing.
- **Never:** log out, change passwords or 2FA, edit billing or payout settings, print or copy credential files.
- After a timeout, check what actually happened before retrying.

## Tools and credentials

- Use the project's own wrappers for each CLI (Google Workspace, Meta Ads). Each one clears inherited credentials and loads only this restaurant's secrets file from outside the repo.
- Start every ads session by reading the ad account and comparing its ID and name with `workspace.json`.

## After the task

- Append a dated one-line note (no IDs, phone numbers or customer details) to `browser/learnings.md` when you learn something the next agent needs (a trap, a faster path, a UI change).
- Suggest changes to `sites.md` in your final message instead of editing it.
- If a trap repeats, propose a check for `tools/preflight.py`.
