---
name: restaurant-browser
description: Destinations, identity checks and approval rules for browser work (Business Suite, Ads Manager, Google Ads, Business Profile, delivery dashboards) for the restaurant in this workspace.
---

# Browser work

Use a real browser profile that belongs to this restaurant only, already signed in. Open the exact URLs in [sites.md](../../browser/sites.md). Read [learnings.md](../../browser/learnings.md) for the site before starting. If a login is missing, ask the owner to sign in; never type credentials yourself.

Read pages as text (accessibility snapshot or `document.body.innerText`), not by guessing from a screenshot. Numbers, names and IDs must come from the page text.

## Account rules

- **Identity:** before any write (post, reply, message, review answer, price, menu, hours, ad), check that the page, account or store shown matches `workspace.json`. If it is anything else, stop without acting.
- **Some sites switch stores on their own.** A sidebar link can open a different store even after you selected the right one. Check the store name and ID on the detail page right before editing.
- **Confirm before writing:** get the owner's explicit yes before publishing, scheduling, replying, messaging, editing posts or ads, or changing prices, menus or opening hours. Reading, checking, reporting and drafting need no approval.
- Never log out, change passwords or 2FA, or edit billing or payout settings.

## After the task

Append a dated one-line note to `learnings.md` when you learn something a later agent needs. Suggest changes to `sites.md` in your final message instead of editing it.
