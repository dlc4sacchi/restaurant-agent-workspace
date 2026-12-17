---
name: restaurant-delivery-watch
description: Read-only scheduled check of a delivery dashboard (Wolt first). Reads store status, paused items, orders and rating, alerts the owner when something is wrong, and only proposes fixes.
---

# Delivery watch

Run on a schedule during opening hours, every 15 minutes. Each run:

1. Open the store's dashboard from `browser/sites.md` in this restaurant's browser profile.
2. Save the page text as a capture (`docs/capture-format.md`), named `YYYY-MM-DDTHH-MM.txt` in local time, and pass it to the adapter (`tools/watch/wolt.py`).
3. If the adapter reports a login page, a 2FA prompt or a page it can't read fully, **stop**. Send the owner one message asking them to sign in. Don't read anything else until a dashboard is back. Never enter credentials or codes.
4. If the venue name or venue ID doesn't match `workspace.json`, stop and report it.
5. Otherwise evaluate with `tools/watch/core.py`, keeping one `WatchState` between runs so an outage is reported once:
   - store offline or paused during opening hours → one alert with a proposed "set store online", then a note when it's back
   - unavailable items not yet reported, including ones paused before opening → alert with a proposed "unpause items"
   - orders far below what's normal for this weekday and hour → info alert
6. Append the reading and any alerts to the audit log (JSON Lines, kept private). A rejected reading is logged as a reason code only.
7. Proposed fixes are dry-run. Only the owner can approve one. After a yes, follow the browser skill's identity rules before clicking anything.

Outside opening hours an offline store is normal and produces no alert.

## Evaluating it

Restaurant staff keep a short incident log (`incidents.json`: the time window it covers, then time, code and note per incident) that the watch never writes to. `python3 -m tools.watch.replay <folder>` replays saved captures and reports, per scheduled 15-minute slot in opening hours: verified readings, missing and failed checks, incidents caught by the next check, caught late or missed, and false alerts. Each alert can match one incident. Without a staff log it says recall can't be measured. Without a baseline, quiet periods are reported as not evaluable rather than as passes.
