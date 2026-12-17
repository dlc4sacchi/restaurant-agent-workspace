# Capture format

The checks in `tools/` don't read screenshots or HTML. Before running them, the agent reads the page as text (an accessibility snapshot or `document.body.innerText`) and writes the values it needs into a small capture file, one labelled value per line. The checks then compare that file with `workspace.json`.

The capture step is done by the agent in the browser and isn't part of this repository. That's where the remaining risk lies: if the agent copies the wrong value into the capture, the check compares the wrong value. The format is strict so that a missing, empty or doubled value stops the check instead of passing it.

## Rules the checks enforce

- One value per line, as `Label: value`. An empty value stays empty; it never borrows the next line.
- A label that appears twice with different values is ambiguous and stops the check.
- Checkboxes are read only from their own line (`[x] AI-generated`). The same words inside a caption don't count.
- Placements are read only from a `Placements:` line or a line containing nothing but platform names. A platform named in a caption doesn't count, and the selected set must equal the requested set exactly.

## Meta post or ad (`tools/preflight.py`)

```
Post to: Example Kebab                 # or "Facebook Page:" on an ad preview
Page ID: 100000000000001               # required
Instagram account: @example.kebab.demo # required when Instagram is selected
Ad account: Example Kebab – Warszawa (PLN) · 000000000000001   # ads only; exactly one ID
Phone number: +48 000 000 000          # call ads: editor field
Dials: +48 000 000 000                 # call ads: preview; every phone shown must match
[x] AI-generated
Placements: Facebook, Instagram
Caption: free text, never used for any check
```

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

A login form anywhere in the text means the session expired, even if an old dashboard is still visible behind it. A verification-code prompt with a Verify button means 2FA. Anything else that's incomplete, such as a missing field, an unknown status or a list still loading, is reported as unreadable with the reason.

File names are the check time in the restaurant's local time: `2026-11-20T18-15.txt`. The fixtures in `tests/fixtures/` are synthetic examples of this format, not recordings of a real store.
