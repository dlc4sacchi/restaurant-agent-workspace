import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools.watch.core import AuditLog, WatchState, evaluate, is_open
from tools.watch.replay import replay
from tools.watch.wolt import WoltAdapter

ROOT = Path(__file__).resolve().parent.parent
WS = json.loads((ROOT / "workspace.example.json").read_text(encoding="utf-8"))
WOLT = ROOT / "tests" / "fixtures" / "wolt"
FRIDAY_EVENING = datetime(2026, 11, 20, 19, 0)


def text(name):
    return (WOLT / name).read_text(encoding="utf-8")


DASH = text("2026-11-20T18-00_ok.txt")
PAUSED = text("2026-11-20T18-15_item-paused.txt")
OFFLINE = text("2026-11-20T18-30_tablet-offline.txt")
LOGIN = text("2026-11-20T18-45_login-expired.txt")


def read(t):
    return WoltAdapter().read(t)


def codes(alerts):
    return [a.code for a in alerts]


def run_replay(samples, incidents=None, baseline=None, ws=WS):
    """samples: [("2026-11-20T18-00", text)], incidents: list or dict as in incidents.json."""
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        for stamp, body in samples:
            (folder / f"{stamp}.txt").write_text(body, encoding="utf-8")
        if incidents is not None:
            (folder / "incidents.json").write_text(json.dumps(incidents), encoding="utf-8")
        return replay(folder, ws, baseline=baseline)


class Adapter(unittest.TestCase):
    def test_reads_dashboard(self):
        o = read(PAUSED)
        self.assertEqual((o.session, o.store_id, o.store_status, o.orders_today, o.paused_items),
                         ("ok", "wolt-store-id", "online", 34, ["Falafel wrap"]))

    def test_login_page_is_not_a_dashboard(self):
        self.assertEqual(read(LOGIN).session, "expired")

    def test_login_form_over_old_dashboard_is_expired(self):
        self.assertEqual(read("Log in to Wolt Merchant\n" + OFFLINE).session, "expired")

    def test_2fa_page(self):
        self.assertEqual(read(text("2026-11-20T19-00_2fa.txt")).session, "2fa")

    def test_footer_mentioning_verification_code_is_not_2fa(self):
        self.assertEqual(read(DASH + "\nHelp with your verification code").session, "ok")

    def test_unknown_page(self):
        self.assertEqual(read("Something went wrong").session, "unknown")

    def test_loading_status_is_unknown(self):
        o = read(DASH.replace("Store status: Online", "Store status: Loading"))
        self.assertEqual(o.session, "unknown")

    def test_truncated_item_list_is_unknown(self):
        self.assertEqual(read(DASH.replace("items (0)", "items (1)")).session, "unknown")

    def test_missing_store_id_is_unknown(self):
        self.assertEqual(read(DASH.replace("Venue ID: wolt-store-id\n", "")).session, "unknown")

    def test_conflicting_store_ids_are_unknown(self):
        self.assertEqual(read(DASH + "\nVenue ID: wrong_id").session, "unknown")


class Rules(unittest.TestCase):
    def test_expired_login_stops_all_other_checks(self):
        self.assertEqual(codes(evaluate(read(LOGIN), WS, FRIDAY_EVENING)), ["login_expired"])

    def test_offline_in_opening_hours_proposes_fix_needing_owner(self):
        a = next(a for a in evaluate(read(OFFLINE), WS, FRIDAY_EVENING) if a.code == "store_offline")
        self.assertTrue(a.fix.requires_owner_yes)

    def test_offline_after_closing_is_quiet(self):
        late = datetime(2026, 11, 20, 23, 30)
        self.assertEqual(evaluate(read(text("2026-11-20T23-30_closed.txt")), WS, late), [])

    def test_wrong_store_name_stops(self):
        o = read(DASH.replace("Venue: Example Kebab", "Venue: Other Restaurant"))
        self.assertEqual(codes(evaluate(o, WS, FRIDAY_EVENING)), ["wrong_store"])

    def test_right_name_wrong_store_id_stops(self):
        o = read(DASH.replace("wolt-store-id", "another-store"))
        self.assertEqual(codes(evaluate(o, WS, FRIDAY_EVENING)), ["wrong_store"])

    def test_quiet_compared_with_baseline(self):
        o = read(DASH)
        o.orders_today = 4
        self.assertIn("quiet", codes(evaluate(o, WS, FRIDAY_EVENING, None, {"fri-19": 40})))

    def test_four_failure_kinds_are_told_apart(self):
        closed = datetime(2026, 11, 20, 23, 30)
        self.assertEqual(codes(evaluate(read(OFFLINE.replace("Unavailable items (1)\n- Falafel wrap",
                                                             "Unavailable items (0)")), WS, FRIDAY_EVENING)),
                         ["store_offline"])
        self.assertEqual(codes(evaluate(read(LOGIN), WS, FRIDAY_EVENING)), ["login_expired"])
        self.assertEqual(codes(evaluate(read(DASH.replace("wolt-store-id", "x")), WS, FRIDAY_EVENING)),
                         ["wrong_store"])
        self.assertEqual(codes(evaluate(read(text("2026-11-20T23-30_closed.txt")), WS, closed)), [])

    def test_continuing_outage_alerts_once_then_reports_recovery(self):
        s = WatchState()
        seen = [codes(evaluate(read(t), WS, FRIDAY_EVENING + timedelta(minutes=15 * i), s))
                for i, t in enumerate([OFFLINE, OFFLINE, OFFLINE, DASH])]
        self.assertEqual(seen, [["store_offline", "items_paused"], [], [], ["back_online"]])

    def test_item_paused_before_opening_alerts_at_first_open_check(self):
        s = WatchState()
        self.assertEqual(evaluate(read(PAUSED), WS, datetime(2026, 11, 20, 9, 45), s), [])
        self.assertEqual(codes(evaluate(read(PAUSED), WS, datetime(2026, 11, 20, 10, 0), s)), ["items_paused"])


class Hours(unittest.TestCase):
    def test_overnight_hours(self):
        ws = {"opening_hours": {"fri": ["22:00", "02:00"]}}
        self.assertTrue(is_open(ws, datetime(2026, 11, 20, 23, 0)))
        self.assertTrue(is_open(ws, datetime(2026, 11, 21, 1, 0)))
        self.assertFalse(is_open(ws, datetime(2026, 11, 21, 2, 0)))
        self.assertFalse(is_open(ws, datetime(2026, 11, 20, 21, 59)))

    def test_timezone_aware_time_uses_restaurant_timezone(self):
        # 17:30 UTC is 18:30 in Warsaw in November.
        self.assertTrue(is_open(WS, datetime(2026, 11, 20, 17, 30, tzinfo=timezone.utc)))
        self.assertFalse(is_open(WS, datetime(2026, 11, 20, 8, 30, tzinfo=timezone.utc)))


class Replay(unittest.TestCase):
    def test_friday_evening_replay(self):
        r = replay(WOLT, WS)
        self.assertEqual(r["scheduled_open_checks"], 6)       # 18:00 to 19:15
        self.assertEqual(r["verified_open_checks"], 4)        # login and 2FA checks failed
        self.assertEqual(r["caught_by_next_check"], 2)
        self.assertEqual((r["missed"], r["false_alerts"]), ([], []))

    def test_missing_slot_counts_as_failed_check(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-30", DASH)], [])
        self.assertEqual((r["scheduled_open_checks"], r["verified_open_checks"]), (3, 2))
        self.assertEqual(r["missing_slots"], ["2026-11-20T18:15:00"])

    def test_two_captures_in_one_slot_count_once(self):
        r = run_replay([("2026-11-20T18-00_a", DASH), ("2026-11-20T18-00_b", DASH)], [])
        self.assertEqual((r["scheduled_open_checks"], r["verified_open_checks"], len(r["duplicates"])), (1, 1, 1))

    def test_after_hours_checks_do_not_count(self):
        r = run_replay([("2026-11-20T22-45", DASH), ("2026-11-20T23-30", DASH)], [])
        self.assertEqual(r["scheduled_open_checks"], 1)

    def test_one_alert_matches_one_incident(self):
        r = run_replay([("2026-11-20T18-15", PAUSED)],
                       [{"at": "2026-11-20T18:05", "code": "items_paused"},
                        {"at": "2026-11-20T18:10", "code": "items_paused"}])
        self.assertEqual((r["caught_by_next_check"], len(r["missed"])), (1, 1))

    def test_wrong_store_is_a_failed_check_not_a_reading(self):
        r = run_replay([("2026-11-20T18-00", PAUSED.replace("Example Kebab", "Other Restaurant")),
                        ("2026-11-20T18-15", PAUSED)],
                       [{"at": "2026-11-20T18:10", "code": "items_paused"}])
        self.assertEqual((r["verified_open_checks"], r["caught_by_next_check"], r["false_alerts"]), (1, 1, []))

    def test_persistent_outage_is_one_alert(self):
        r = run_replay([("2026-11-20T18-00", OFFLINE), ("2026-11-20T18-15", OFFLINE), ("2026-11-20T18-30", OFFLINE)],
                       [{"at": "2026-11-20T17:59", "code": "store_offline"},
                        {"at": "2026-11-20T17:59", "code": "items_paused"}])
        self.assertEqual([a[1] for a in r["alerts"]], ["store_offline", "items_paused"])
        self.assertEqual((r["caught_by_next_check"], r["false_alerts"]), (2, []))

    def test_late_alert_is_reported_as_late(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-15", LOGIN), ("2026-11-20T18-30", PAUSED)],
                       [{"at": "2026-11-20T18:05", "code": "items_paused"}])
        self.assertEqual((r["caught_by_next_check"], len(r["caught_late"])), (0, 1))

    def test_without_staff_log_nothing_is_scored(self):
        r = run_replay([("2026-11-20T18-15", PAUSED)])
        self.assertFalse(r["ground_truth"])
        self.assertIsNone(r["incidents"])

    def test_quiet_alert_without_incident_is_false(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-15", LOGIN)], [], {"fri-18": 200})
        self.assertEqual(len(r["false_alerts"]), 1)          # quiet, unconfirmed by staff
        self.assertEqual(len(r["failed_checks"]), 1)         # login is a failed check, not a false alert

    def test_timezone_offset_in_staff_log(self):
        r = run_replay([("2026-11-20T18-15", PAUSED)], [{"at": "2026-11-20T18:10+01:00", "code": "items_paused"}])
        self.assertEqual(r["caught_by_next_check"], 1)

    def test_quiet_week(self):
        days = [datetime(2026, 11, 16) + timedelta(days=i) for i in range(7)]
        quiet = DASH.replace("Orders today: 31", "Orders today: 3")
        samples = [(d.strftime("%Y-%m-%dT19-00"), quiet) for d in days]
        log = {"from": "2026-11-16T19:00", "to": "2026-11-22T19:00",
               "incidents": [{"at": d.strftime("%Y-%m-%dT18:55"), "code": "quiet"} for d in days]}
        baseline = {f"{d.strftime('%a').lower()}-19": 40 for d in days}
        with_baseline = run_replay(samples, log, baseline)
        self.assertEqual(with_baseline["caught_by_next_check"], 7)
        without = run_replay(samples, log)
        self.assertEqual((without["caught_by_next_check"], len(without["unevaluable"]), without["missed"]), (0, 7, []))

    def test_bad_folders_raise(self):
        with self.assertRaises(FileNotFoundError):
            replay(Path("/nonexistent/folder"), WS)
        with self.assertRaises(ValueError):
            run_replay([])


class Audit(unittest.TestCase):
    def test_failed_checks_are_logged_and_ids_shortened(self):
        with tempfile.TemporaryDirectory() as d:
            log = AuditLog(Path(d) / "audit.jsonl")
            for t in (LOGIN, PAUSED):
                o = read(t)
                log.write(FRIDAY_EVENING, o, evaluate(o, WS, FRIDAY_EVENING))
            recs = [json.loads(line) for line in log.path.read_text().splitlines()]
        self.assertEqual([r["observation"]["session"] for r in recs], ["expired", "ok"])
        self.assertEqual(recs[0]["alerts"][0]["code"], "login_expired")
        self.assertNotIn("wolt-store-id", json.dumps(recs))


if __name__ == "__main__":
    unittest.main()
