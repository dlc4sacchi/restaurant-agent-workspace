# Incident: a post went out on the wrong restaurant's Page

## What happened

I run the online side of several restaurants. Their Facebook Pages are all managed from one Meta login. Early on, an agent preparing a post for one restaurant published it on another restaurant's Page.

No account was compromised, but it showed the setup was trusting two things it shouldn't have:

- **The screen.** Business Suite remembers the last Page you used and can land on it after a redirect. The composer looked normal.
- **The agent's memory.** One shared set of instructions covered all the restaurants, so "post this for the shop" was ambiguous.

## What changed

1. **One workspace per restaurant.** Each restaurant got its own folder, `AGENTS.md`, skills and browser profile. A task for another brand stops and moves to that brand's workspace.
2. **Identities live in config.** `workspace.json` names the only Page, Instagram account and ad account an agent may touch.
3. **Check before, and right before.** The agent checks the active Page when it starts and again immediately before any write. It opens Business Suite with the Page's `asset_id` pinned in the URL.
4. **Read text, not pixels.** Names and IDs are read from page text and compared exactly, not guessed from a screenshot.
5. **Stop, don't fix.** If anything doesn't match, the agent stops and asks. It never switches Pages to make a mismatch work.
6. **The owner sees a preview and says yes.** Nothing is published without it.

`tools/preflight.py` encodes steps 2, 4 and 5 for a text capture of the page (see `capture-format.md`). `tests/test_preflight.py::test_wrong_page_stops` runs it on a synthetic reconstruction of the incident, not a recording of it. Other tests cover ways the check was found to pass by mistake, such as a missing or second Page ID, the right name with the wrong ID, a disclosure or platform named only in the caption, and an empty field. That list comes from people trying to break it, so it isn't complete.

## Later traps that became checks

| Trap | Check |
|---|---|
| Meta's ad editor cleared the phone number on call ads after a media swap | `check_phone` |
| The media wizard unticked the AI disclosure | `check_ai_disclosure` |
| Ad Centre defaulted to an unrelated ad account with the right Page preview | `check_ad_account` |
| A cross-post went to only one platform | `check_destinations` |
