# Restaurant agent workspace

A template for running a small restaurant's online side with coding agents: social posts, Meta and Google ads, menu prices and delivery-app listings. Each restaurant gets its own folder, its own rules and its own skills, so an agent working for one restaurant can't wander into another's accounts.

I run the online side of three Warsaw restaurants this way, with Claude Code and Codex driving a real signed-in browser. Those workspaces are private because they contain account IDs, prices and owner details. This repo is a cleaned-up copy of the structure and rules, with the real names, IDs, prices, phone numbers and logins removed. The `tools/` folder is new: it turns checks my agents follow as written rules into code that can be tested.

## What's in it

| Path | What it is |
|---|---|
| `AGENTS.md` | Instructions every agent reads first: folder layout, identity rules, what needs the owner's approval. `CLAUDE.md` points here. |
| `workspace.example.json` | The one place that says which Page, ad account, Instagram and delivery stores belong to this restaurant. Copy to `workspace.json` (gitignored). |
| `skills/` | Project skills for browser work, Meta ads and posting, and the delivery watch. Symlink into `.claude/skills`, `.codex/skills`, `.cursor/skills` and `.opencode/skills` so every agent tool reads the same files. |
| `browser/` | `sites.example.md` lists the exact dashboard URLs. `learnings.md` is where agents write down traps they hit, dated, one line each, and read them before the next run. |
| `brandkit/`, `prices/`, `final/` | Brand rules, in-store and delivery prices, and approved, published work with trackers. |
| `tools/preflight.py` | Pre-publish check. Reads the composer or ad preview as page text and stops unless the Page, ad account, phone number, AI disclosure and destinations are all correct. |
| `tools/watch/` | A read-only delivery dashboard watch (Wolt first), with a replay runner that scores it against a staff incident log. |
| `docs/` | The incident that started this and the checks that came out of it. |

## Why it's built like this

One Meta login manages the Pages of several restaurants. Early on, an agent posted one restaurant's post on another restaurant's Page. The fix was to stop trusting the screen and the agent's memory:

1. **One workspace per restaurant.** Separate folders, rules and skills. A task for the wrong brand stops and is routed to its own workspace.
2. **Identity from config, checked on the page.** The agent compares the Page name and ID, ad account ID and phone number in the page text with `workspace.json` before and right before any write. A mismatch means stop, never "switch Pages to make it work".
3. **Learnings become checks.** Every trap goes into `browser/learnings.md` (for example: Meta's ad editor clears the phone number after a media swap; the media wizard can untick the AI disclosure; Ad Centre can default to an unrelated ad account). Repeated traps become a line in `preflight.py`.
4. **The owner approves every write.** Reading, reporting and drafts run freely. Publishing, scheduling, replying, ads, budgets, prices, menus and hours wait for an explicit yes. Logins, passwords, 2FA, billing and payouts are never touched.

## Try it

Needs Python 3.10+ and nothing else.

```sh
python3 -m unittest discover -s tests -t .

# The wrong-page incident, replayed: exits 1 and says why
python3 tools/preflight.py --workspace workspace.example.json --kind post \
  --ai-generated --dest Facebook --dest Instagram tests/fixtures/meta/post_wrong_page.txt

# A Friday evening on Wolt: paused item, offline tablet, expired login, 2FA prompt, closing time
python3 -m tools.watch.replay tests/fixtures/wolt --workspace workspace.example.json
```

Replay output:

```
2026-11-20T18:15:00  items_paused   wolt: newly unavailable: Falafel wrap.  [proposed, needs owner yes: unpause_items]
2026-11-20T18:30:00  store_offline  wolt: store is offline during opening hours.  [proposed, needs owner yes: set_store_online]
2026-11-20T18:45:00  login_expired  wolt: signed out. Checks are paused until the owner signs in again.
2026-11-20T19:00:00  needs_2fa      wolt: asking for a verification code. Only the owner can enter it.

checks: 7  readable: 71%  incidents caught by next check: 2/2  false alerts: 0
```

The fixtures are synthetic page text shaped like the real dashboards, not recordings of a real store.

## Status and limits

- The workspace structure, rules, skills and learnings format are what I use day to day. The tools are a first version written for this template.
- The Wolt adapter reads page text with labelled lines. Real dashboards change, so label patterns live in one table in `tools/watch/wolt.py`.
- The watch only proposes fixes. Nothing in this repo clicks, publishes or spends.
- Only Wolt has an adapter so far. Uber Eats, Pyszne, Glovo and Bolt Food would each need one. Logging, alerting and approval are shared.

## Using it for your own restaurant

1. Copy the repo and fill in `workspace.json` from the example.
2. Replace the placeholders in `AGENTS.md`, `browser/sites.example.md` (rename to `sites.md`) and `brandkit/README.md`.
3. Symlink `skills/` into each agent tool's skills folder.
4. Keep credentials out of the repo. Each tool loads its own secrets file from outside the workspace.

## License

MIT
