---
name: restaurant-delivery-watch
description: Read-only scheduled check of a delivery dashboard (Wolt first). Reads store status, paused items, orders and rating, alerts the owner when something is wrong, and only proposes fixes.
---

# Delivery watch

Run on a schedule during opening hours, every 15 minutes. Each run:

1. Open the store's dashboard from `browser/sites.md` in this restaurant's browser profile.
2. Save the page text and pass it to the adapter (`tools/watch/wolt.py`).
3. If the adapter reports a login page or a 2FA prompt, **stop**. Send the owner one message asking them to sign in. Don't read anything else until a dashboard is back. Never enter credentials or codes.
4. If the store name doesn't match `workspace.json`, stop and report it.
5. Otherwise evaluate with `tools/watch/core.py`:
   - store offline or paused during opening hours → alert with a proposed "set store online"
   - newly unavailable items → alert with a proposed "unpause items"
   - orders far below what's normal for this weekday and hour → info alert
6. Append the reading and any alerts to the audit log (JSON Lines).
7. Proposed fixes are dry-run. Only the owner can approve one. After a yes, follow the browser skill's identity rules before clicking anything.

Outside opening hours an offline store is normal and produces no alert.

## Evaluating it

Restaurant staff keep a short incident log (`incidents.json`: time, code, note) that the watch never writes to. `python3 -m tools.watch.replay <folder>` replays saved readings, then reports the share of checks that returned a reading, incidents caught by the next check, missed incidents and false alerts.
