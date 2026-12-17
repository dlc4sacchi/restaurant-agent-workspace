import json
import unittest
from pathlib import Path

from tools.preflight import run

ROOT = Path(__file__).resolve().parent.parent
WS = json.loads((ROOT / "workspace.example.json").read_text(encoding="utf-8"))
FIX = ROOT / "tests" / "fixtures" / "meta"


def checks(name, kind, ai=True, dest=("Facebook", "Instagram")):
    text = (FIX / name).read_text(encoding="utf-8")
    return {c.name: c for c in run(text, WS, kind, ai, list(dest))}


class Preflight(unittest.TestCase):
    def test_correct_post_passes(self):
        self.assertTrue(all(c.ok for c in checks("post_ok.txt", "post").values()))

    def test_wrong_page_stops(self):
        # Replays the real incident: one Meta login manages several restaurants' pages,
        # and a post meant for one restaurant was about to go out on another's page.
        c = checks("post_wrong_page.txt", "post")
        self.assertFalse(c["page"].ok)
        self.assertIn("Other Restaurant", c["page"].detail)

    def test_correct_call_ad_passes(self):
        self.assertTrue(all(c.ok for c in checks("call_ad_ok.txt", "call_ad").values()))

    def test_cleared_phone_stops(self):
        self.assertFalse(checks("call_ad_phone_cleared.txt", "call_ad")["phone"].ok)

    def test_reset_ai_disclosure_stops(self):
        self.assertFalse(checks("call_ad_disclosure_reset.txt", "call_ad")["ai_disclosure"].ok)

    def test_unrelated_ad_account_stops(self):
        c = checks("ad_wrong_account.txt", "call_ad", dest=("Facebook",))
        self.assertFalse(c["ad_account"].ok)

    def test_missing_destination_badge_stops(self):
        c = checks("ad_wrong_account.txt", "call_ad", dest=("Facebook", "Instagram"))
        self.assertFalse(c["destinations"].ok)

    def test_no_page_field_refuses_to_guess(self):
        c = {x.name: x for x in run("Create post\nCaption: hi", WS, "post", False, [])}
        self.assertFalse(c["page"].ok)


if __name__ == "__main__":
    unittest.main()
