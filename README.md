# Restaurant agent workspace

These are sanitized versions of the workspace rules I use with restaurant clients. I wrote the Python checks for this sample and tested them on synthetic text. They return a preview recommendation and replay alerts offline. Browser capture, scheduling, owner approval and publication happen outside this repository.

I run the online side of three Warsaw restaurants (social posts, Meta and Google ads, menu prices and delivery-app listings) with Claude Code and Codex driving a real signed-in browser. Each restaurant has its own private workspace with account IDs, prices and owner details. This repo copies their structure, rules, skills and learnings with real names, IDs, prices, phone numbers, dates and logins removed. The `tools/` folder is new: it turns rules my agents follow as written instructions into code with tests.

![Demo: preflight stops on the wrong Page, passes on the right one, stops on a reset AI disclosure; then the Wolt replay and the test suite](docs/demo/demo.gif)

The demo is rendered by `docs/demo/make_demo.py` from the real output of the commands it shows, run on the synthetic captures in `tests/fixtures/`.

## What's in it

| Path | What it is |
|---|---|
| `AGENTS.md` | Instructions every agent reads first: folder layout, identity rules, what needs the owner's approval. `CLAUDE.md` points here. |
| `workspace.example.json` | The one place that says which Page, ad account, Instagram account and delivery stores belong to this restaurant. Copy to `workspace.json` (gitignored). |
| `skills/` | Project skills for browser work, Meta ads and posting, and the delivery watch. Symlink into `.claude/skills`, `.codex/skills`, `.cursor/skills` and `.opencode/skills` so every agent tool reads the same files. |
| `browser/` | `sites.example.md` lists the exact dashboard URLs. `learnings.md` is where agents write down traps, one line each, and read them before the next run. |
| `brandkit/`, `prices/`, `final/` | Brand rules, in-store and delivery prices, and approved, published work with trackers. Only the `*.example.*` files are tracked. |
| `tools/preflight.py` | Pre-publish check on a text capture of the composer or ad preview: Page name and ID, Instagram account, ad account, every phone number shown, AI disclosure and exact placements. |
| `tools/watch/` | A read-only delivery dashboard watch (Wolt first) and a replay runner that scores it per scheduled check against a staff incident log. |
| `docs/` | The capture format the tools expect, and the incident that started this. |

## Why it's built like this

One Meta login manages the Pages of several restaurants. Early on, an agent posted one restaurant's post on another restaurant's Page. The changes since then:

1. **One workspace per restaurant.** Separate folders, rules and skills. A task for another brand stops and moves to that brand's workspace. This is a convention the agents follow, not a technical boundary: the shared login can still reach every Page, which is why the checks below exist.
2. **Identity from config, checked on the page.** Before and right before any write, the agent compares the Page name and ID, Instagram account, ad account and phone number on the page with `workspace.json`. A mismatch means stop, never "switch Pages to make it work".
3. **Learnings become checks.** Every trap goes into `browser/learnings.md` (Meta's ad editor clearing the phone number after a media swap, the media wizard unticking the AI disclosure, Ad Centre defaulting to an unrelated ad account). Traps that repeat become a check in `preflight.py` with a test.
4. **The owner approves every write.** Reading, reporting and drafts run freely. Publishing, scheduling, replying, ads, budgets, prices, menus and hours wait for an explicit yes. Logins, passwords, 2FA, billing and payouts are never touched.

## Try it

Needs Python 3.10+ and nothing else.

```sh
python3 -m unittest discover -s tests -t .

# The wrong-page incident as a synthetic capture: exits 1 and says why
python3 tools/preflight.py --workspace workspace.example.json --kind post \
  --ai-generated yes --dest Facebook --dest Instagram tests/fixtures/meta/post_wrong_page.txt

# A synthetic Friday evening on Wolt: paused item, offline tablet, expired login, 2FA prompt
python3 -m tools.watch.replay tests/fixtures/wolt --workspace workspace.example.json
```

Replay output:

```
2026-11-20T18:15:00  items_paused   wolt: unavailable: Falafel wrap.  [proposed, needs owner yes: unpause_items]
2026-11-20T18:30:00  store_offline  wolt: store is offline during opening hours.  [proposed, needs owner yes: set_store_online]
2026-11-20T18:45:00  login_expired  wolt: signed out. Checks are paused until the owner signs in again.
2026-11-20T19:00:00  needs_2fa      wolt: asking for a verification code. Only the owner can enter it.
2026-11-20T19:15:00  back_online    wolt: store is online again.

scheduled checks in opening hours: 6  verified readings: 4 (67%)  missing: 0  failed: 2
FAILED  2026-11-20T18:45:00 login_expired
FAILED  2026-11-20T19:00:00 needs_2fa
incidents caught by next check: 2/2  late: 0  missed: 0  not evaluable: 0  false alerts: 0
```

The captures and the incident log in `tests/fixtures/` were written for these tests. They are not recordings of a real store, so the numbers above only show that the scoring works.

## How the scoring works

The full rules are at the top of `tools/watch/replay.py`. In short:

- Checks are scheduled every 15 minutes on the quarter hour, and only slots in opening hours inside the staff log's window count. A missing capture, one taken more than 5 minutes late, an expired login, a 2FA prompt, a half-loaded page or the wrong store counts as a failed check.
- Two captures in one slot count once. Checks after closing don't count.
- An incident's next check is the next scheduled check in opening hours, so a problem logged just before closing is scored at the first check of the next opening. It is "caught" if a matching alert (same code, same item when staff name one) came by that check, or if that check still showed the problem and the owner had already been told before staff logged it. A matching alert within an hour after the next check is "late"; none is "missed".
- Each alert can credit one incident per item it names, whichever rule credits it, so no alert counts twice. On-time matches come first and incidents naming an item go before generic ones, so the result doesn't depend on input order. Restaurant alerts that credit no incident are false alerts. Failed checks are reported separately.
- A store that's offline while closed isn't an incident. Each opening starts fresh, so anything still wrong at the first open check is reported again; within a day, an outage or quiet spell is one alert.
- Without a staff log, recall and false alerts are not evaluated. A quiet incident in an hour the order baseline doesn't cover is "not evaluable" and left out of recall.
- `tests/test_watch.py::Replay::test_complete_synthetic_week` checks the scoring on a synthetic week: 364 scheduled checks with 11 missing captures, 6 failed readings and 3 incidents (two caught on time, one late because the next capture was missing).

## Status and limits

- The structure, rules, skills and learnings format are what I use day to day. The tools are a first version written for this template and haven't been run against live dashboards yet.
- The checks are only as good as the capture. An agent that copies the wrong value into the capture file defeats them, so the owner still sees the real preview before approving.
- Credentials, browser capture, scheduling, alert delivery and the approval step live outside this repo.
- Only Wolt has an adapter. Uber Eats, Pyszne, Glovo and Bolt Food would each need one; logging, alerts and scoring are shared.
- Dashboard labels change. They live in one table in `tools/watch/wolt.py`.

## Using it for your own restaurant

1. Copy the repo and fill in `workspace.json` from the example.
2. Replace the placeholders in `AGENTS.md`, `browser/sites.example.md` (rename to `sites.md`) and `brandkit/README.md`.
3. Symlink `skills/` into each agent tool's skills folder.
4. Keep credentials, captures, audit logs and incident logs out of the repo. `.gitignore` covers the default paths.

## License

MIT
