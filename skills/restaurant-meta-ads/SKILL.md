---
name: restaurant-meta-ads
description: Use for this restaurant's Meta ads, ad reports, ad changes and Facebook or Instagram posting and scheduling. Applies only to the restaurant in this workspace's workspace.json.
---

# Meta ads and posting

Use these defaults when the request says "our ads", "the shop" or "post this". The shared Facebook login can reach other restaurants. If the requested brand differs from `workspace.json`, stop and route the task to that restaurant's workspace. Never switch Pages to make a mismatch work.

## Expected identities

Read them from `workspace.json` → `meta`: business ID, Page name and ID, Instagram username and user ID, ad account ID. Keep the Page ID shown in Business Suite distinct from any profile URL ID. If the API and Business Suite disagree, stop and resolve the identity before writing.

## Paid ads

1. Start every session by reading the ad account and comparing its ID and name with `workspace.json`.
2. Pass the account explicitly on every call. Use the project's wrapper that clears inherited Meta credentials and loads only this restaurant's secrets file. Never print tokens.
3. For a change, confirm the campaign, ad set, ad or creative belongs to this account. Confirm the Page and Instagram identity on the creative separately.
4. For call ads, after any media swap, check the phone number and country code again. The editor can clear both.
5. After choosing media, check the AI disclosure again. The media wizard can reset it.
6. The Ad Centre can default to an unrelated ad account even when the Page preview is right. Check the account, not the preview.
7. Write the preview's page text into a capture file (`docs/capture-format.md`) and run `tools/preflight.py --kind ad` or `--kind call_ad` with `--ai-generated yes|no` and one `--dest` per placement the owner asked for. A STOP means don't continue. A GO means show the owner the preview; it is not approval.

## Organic posts

1. Open Business Suite with the Page's `asset_id` pinned. Check the business and Page selector after every redirect. If it lands on another restaurant, stop.
2. In the composer, verify "Post to" and only the destinations the owner asked for. A linked Instagram account doesn't mean "post to both".
3. For cross-posts, check each platform's preview, date and time separately, then check both badges in Planner after publishing.
4. Write the composer's page text into a capture file and run `tools/preflight.py --kind post` with the same flags. A GO only means the owner sees the preview next.

## Approval

Read-only checks and local drafts can proceed. Get the owner's explicit yes before any external write: creating a paused ad, changing budget or delivery, deleting, publishing, scheduling or replying. Say which restaurant, the exact target and change, the spend and the timing. Recheck identities immediately before acting. Stop on uncertainty. After a timeout, check the result before retrying.
