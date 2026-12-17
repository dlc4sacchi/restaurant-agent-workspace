# Capture format

The checks in `tools/` don't read screenshots or HTML. Before running them, the agent reads the page as text (an accessibility snapshot or `document.body.innerText`) and writes the values it needs into a small capture file. The checks then compare that file with `workspace.json`.

The capture step is done by the agent in the browser and isn't part of this repository. That's where the remaining risk lies: if the agent copies the wrong value into the capture, the check compares the wrong value. The format is strict so that a missing, empty, doubled or unexpected value stops the check instead of passing it.

## Meta post or ad (`tools/preflight.py`)

```
Capture: call_ad                       # post | ad | call_ad; must match --kind
Ad preview                             # optional header: Create post, Ad preview, Ad Centre, Preview
Facebook Page: Example Kebab           # or "Post to:" in the post composer; exact name
Page ID: 100000000000001               # required; digits only
Instagram account: @example.kebab.demo # required when Instagram is selected
Ad account: Example Kebab – Warszawa (PLN) · 000000000000001   # ads only: exact name, one ID
Call to action: Call now               # call ads: must equal meta.call_to_action
Phone number: +48 000 000 000          # call ads: editor field
Dials: +48 000 000 000                 # call ads: required, from the preview; every phone shown must match
                                       # (restaurant.phone_e164 must be a full +country number)
[x] AI-generated                       # the checkbox state, on its own line
Placements: Facebook, Instagram        # or a line with only platform names
Caption: "Friday special"              # JSON-quoted, one line, never used for any check
```

Rules the checker enforces:

- Every non-empty line must be one of the forms above. Any other line stops the check, so stray page text can't slip in.
- Each field is read from its own line. An empty value stays empty and never borrows the next line.
- A field that appears twice, even with the same value, two disclosure checkboxes or two placement lines stop the check as ambiguous. The one exception is that a call ad may show the editor's `Phone number` once and the preview's `Dials` once; both must match.
- Fields that don't belong to the declared type stop the check, so a call ad can't be checked as a post.
- Free text is stored with `caption_line()` in `preflight.py`: JSON-quoted on one line, with newlines escaped. An unquoted caption stops the check, which catches a writer that pasted a multi-line caption where a second line could look like a checkbox.
- Output names the field that failed and shows IDs and phone numbers only as their last four digits. It never repeats names, handles or full IDs from the capture.

## Wolt dashboard (`tools/watch/wolt.py`)

```
Wolt Merchant
Venue: Example Kebab
Venue ID: wolt-store-id
Store status: Online                   # Online | Offline | Paused | Temporarily closed
Orders today: 31
Rating: 4.6                            # optional
Unavailable items (1)
- Falafel wrap                         # the count in the header must match the list
```

- A login form anywhere in the text means the session expired, even if an old dashboard is still visible behind it.
- A verification-code prompt with a Verify button means 2FA. Any other mention of a verification code isn't reported as 2FA; it is a line outside the format, so the reading isn't used.
- Every line must be one of the forms above, and each field must appear on exactly one line. A second header or field line (even with the same value), a `Loading…` line, a verification prompt without its button, a list item outside the list, a missing field, an unknown status, a non-numeric count, a rating outside 0 to 5, or an unavailable-items list that is missing, doubled or shorter than its header says makes the reading unusable.
- An unusable reading is reported with a reason code such as `duplicate_orders` or `unrecognised_status`, never with the page's own text.

File names are the check time in the restaurant's local time: `2026-11-20T18-15.txt`. The scoring rules for replays are at the top of `tools/watch/replay.py`. The fixtures in `tests/fixtures/` are synthetic examples of this format, not recordings of a real store.
