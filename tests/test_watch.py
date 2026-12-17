import json
import unittest
from datetime import datetime
from pathlib import Path

from tools.watch.core import evaluate
from tools.watch.replay import replay
from tools.watch.wolt import WoltAdapter

ROOT = Path(__file__).resolve().parent.parent
WS = json.loads((ROOT / "workspace.example.json").read_text(encoding="utf-8"))
WOLT = ROOT / "tests" / "fixtures" / "wolt"
FRIDAY_EVENING = datetime(2026, 11, 20, 19, 0)


def read(name):
    return WoltAdapter().read((WOLT / name).read_text(encoding="utf-8"))


class Adapter(unittest.TestCase):
    def test_reads_dashboard(self):
        o = read("2026-11-20T18-15_item-paused.txt")
        self.assertEqual((o.session, o.store_status, o.orders_today, o.paused_items),
                         ("ok", "online", 34, ["Falafel wrap"]))

    def test_login_page_is_not_a_dashboard(self):
        self.assertEqual(read("2026-11-20T18-45_login-expired.txt").session, "expired")

    def test_2fa_page(self):
        self.assertEqual(read("2026-11-20T19-00_2fa.txt").session, "2fa")

    def test_unknown_page(self):
        self.assertEqual(WoltAdapter().read("Something went wrong").session, "unknown")


class Rules(unittest.TestCase):
    def test_expired_login_stops_all_other_checks(self):
        alerts = evaluate(read("2026-11-20T18-45_login-expired.txt"), WS, FRIDAY_EVENING, None)
        self.assertEqual([a.code for a in alerts], ["login_expired"])

    def test_offline_in_opening_hours_proposes_fix_needing_owner(self):
        alerts = evaluate(read("2026-11-20T18-30_tablet-offline.txt"), WS, FRIDAY_EVENING, None)
        a = next(a for a in alerts if a.code == "store_offline")
        self.assertTrue(a.fix.requires_owner_yes)

    def test_offline_after_closing_is_quiet(self):
        late = datetime(2026, 11, 20, 23, 30)
        self.assertEqual(evaluate(read("2026-11-20T23-30_closed.txt"), WS, late, None), [])

    def test_wrong_store_stops(self):
        o = WoltAdapter().read("Venue: Other Restaurant\nStore status: Online\nOrders today: 3")
        self.assertEqual([a.code for a in evaluate(o, WS, FRIDAY_EVENING, None)], ["wrong_store"])

    def test_quiet_compared_with_baseline(self):
        o = read("2026-11-20T18-00_ok.txt")
        o.orders_today = 4
        codes = [a.code for a in evaluate(o, WS, FRIDAY_EVENING, None, {"fri-19": 40})]
        self.assertIn("quiet", codes)


class Replay(unittest.TestCase):
    def test_friday_evening_replay(self):
        r = replay(WOLT, WS)
        self.assertEqual(r["checks"], 7)
        self.assertEqual(r["caught_by_next_check"], 2)
        self.assertEqual(r["missed"], [])
        self.assertEqual(r["false_alerts"], [])  # paused item isn't re-alerted after re-login


if __name__ == "__main__":
    unittest.main()
