# How the scoring works

The full rules are at the top of [`tools/watch/replay.py`](../tools/watch/replay.py). In short:

- Checks are scheduled every 15 minutes on the quarter hour, and only slots in opening hours inside the staff log's window count. A missing capture, one taken more than 5 minutes late, an expired login, a 2FA prompt, a half-loaded page or the wrong store counts as a failed check.
- Two captures in one slot count once. Checks after closing don't count.
- An incident's next check is the next scheduled check in opening hours, so a problem logged just before closing is scored at the first check of the next opening. It is "caught" if a matching alert (same code, same item when staff name one) came by that check, or if that check still showed the problem and the owner had already been told before staff logged it. A matching alert within an hour after the next check is "late"; none is "missed".
- Each alert can credit one incident per item it names, whichever rule credits it, so no alert counts twice. On-time matches come first and incidents naming an item go before generic ones, so the result doesn't depend on input order. Restaurant alerts that credit no incident are false alerts. Failed checks are reported separately.
- A store that's offline while closed isn't an incident. Each opening starts fresh, so anything still wrong at the first open check is reported again; within a day, an outage or quiet spell is one alert.
- Without a staff log, recall and false alerts are not evaluated. A quiet incident in an hour the order baseline doesn't cover is "not evaluable" and left out of recall.
- `tests/test_watch.py::Replay::test_complete_synthetic_week` checks the scoring on a synthetic week: 364 scheduled checks with 11 missing captures, 6 failed readings and 3 incidents (two caught on time, one late because the next capture was missing).
