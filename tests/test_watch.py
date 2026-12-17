import json
import shutil
import subprocess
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
OFFLINE_ONLY = OFFLINE.replace("Unavailable items (1)\n- Falafel wrap", "Unavailable items (0)")
OTHER_STORE = PAUSED.replace("Example Kebab", "Other Venue").replace("wolt-store-id", "other-store-12345")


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


def window(start, end, incidents):
    d = "2026-11-20T"
    return {"from": d + start, "to": d + end,
            "incidents": [{"at": d + t, "code": c, **extra} for t, c, *rest in incidents
                          for extra in [rest[0] if rest else {}]]}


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
        # Not a 2FA prompt, and not part of the capture format either, so the reading isn't used.
        o = read(DASH + "\nHelp with your verification code")
        self.assertEqual((o.session, o.reason), ("unknown", "unexpected_line"))

    def test_unknown_page(self):
        self.assertEqual(read("Something went wrong").session, "unknown")

    def test_incomplete_or_ambiguous_pages_are_unknown(self):
        cases = {
            "loading status": DASH.replace("Store status: Online", "Store status: Loading"),
            "truncated list": DASH.replace("items (0)", "items (1)"),
            "missing store ID": DASH.replace("Venue ID: wolt-store-id\n", ""),
            "conflicting store IDs": DASH + "\nVenue ID: wrong_id",
            "conflicting ratings": DASH + "\nRating: 1.0",
            "two item lists": PAUSED + "\nUnavailable items (1)\n- Pizza",
            "valid count plus loading count": DASH + "\nOrders today: Loading",
            "identical duplicate line": DASH + "\nOrders today: 31",
            "second header": DASH + "\nWolt Merchant",
            "list item after a blank line": DASH.rstrip() + "\n\n- Falafel wrap",
            "verification prompt without a button": DASH + "\nEnter the verification code\nLoading…",
            "loading line": DASH + "\nLoading…",
            "rating out of range": DASH.replace("Rating: 4.6", "Rating: 87"),
        }
        for name, t in cases.items():
            self.assertEqual(read(t).session, "unknown", name)

    def test_reason_codes_never_repeat_page_text(self):
        o = read(DASH.replace("Store status: Online", "Store status: Secret Value"))
        self.assertNotIn("Secret", o.reason)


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
        self.assertEqual(codes(evaluate(read(OFFLINE_ONLY), WS, FRIDAY_EVENING)), ["store_offline"])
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

    def test_quiet_spell_alerts_once(self):
        s, base = WatchState(), {"fri-18": 200}
        seen = [codes(evaluate(read(DASH), WS, datetime(2026, 11, 20, 18, 15 * i), s, base)) for i in range(4)]
        self.assertEqual(seen, [["quiet"], [], [], []])

    def test_outage_continuing_into_the_next_opening_alerts_again(self):
        s = WatchState()
        self.assertEqual(codes(evaluate(read(OFFLINE_ONLY), WS, datetime(2026, 11, 20, 22, 45), s)), ["store_offline"])
        self.assertEqual(codes(evaluate(read(OFFLINE_ONLY), WS, datetime(2026, 11, 21, 10, 0), s)), ["store_offline"])

    def test_item_still_paused_next_morning_is_reported_again(self):
        s = WatchState()
        evaluate(read(PAUSED), WS, datetime(2026, 11, 20, 22, 45), s)
        self.assertEqual(codes(evaluate(read(PAUSED), WS, datetime(2026, 11, 21, 10, 0), s)), ["items_paused"])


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

    def test_delayed_run_fails_its_slot_and_cannot_score_outside_the_window(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-29", PAUSED)],
                       window("18:00", "18:15", [("18:14", "items_paused")]))
        self.assertEqual((r["verified_open_checks"], r["missing_slots"]), (1, ["2026-11-20T18:15:00"]))
        self.assertEqual((r["caught_by_next_check"], len(r["missed"])), (0, 1))

    def test_run_within_grace_counts_for_its_slot(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-19", PAUSED)],
                       window("18:00", "18:15", [("18:14", "items_paused")]))
        self.assertEqual((r["verified_open_checks"], r["caught_by_next_check"]), (2, 1))

    def test_incidents_before_the_window_are_not_scored(self):
        r = run_replay([("2026-11-20T18-00", PAUSED), ("2026-11-20T18-15", DASH)],
                       window("18:00", "18:15", [("17:49", "items_paused")]))
        self.assertEqual((r["incidents"], r["outside_window"], len(r["false_alerts"])), (0, 1, 1))

    def test_window_must_be_on_quarter_hours_and_in_order(self):
        with self.assertRaises(ValueError):
            run_replay([("2026-11-20T18-01", LOGIN)], window("18:01", "18:15", []))
        with self.assertRaises(ValueError):
            run_replay([("2026-11-20T18-00", DASH)], window("18:15", "18:00", []))

    def test_window_with_no_captures_is_a_total_outage(self):
        r = run_replay([], window("18:00", "18:45", []))
        self.assertEqual((r["scheduled_open_checks"], r["verified_open_checks"], len(r["missing_slots"])), (4, 0, 4))

    def test_one_alert_matches_one_incident(self):
        r = run_replay([("2026-11-20T18-15", PAUSED)],
                       window("18:00", "18:15", [("18:05", "items_paused"), ("18:10", "items_paused")]))
        self.assertEqual((r["caught_by_next_check"], len(r["missed"])), (1, 1))

    def test_old_incident_cannot_take_a_later_incidents_on_time_alert(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-15", DASH), ("2026-11-20T18-30", PAUSED)],
                       window("18:00", "18:30", [("18:01", "items_paused"), ("18:28", "items_paused")]))
        self.assertEqual(r["caught_by_next_check"], 1)
        self.assertEqual(r["missed"], ["items_paused @ 2026-11-20T18:01:00"])

    def test_alert_for_a_different_item_does_not_match(self):
        r = run_replay([("2026-11-20T18-15", PAUSED)],
                       window("18:00", "18:15", [("18:10", "items_paused", {"item": "Kebab plate"})]))
        self.assertEqual((r["caught_by_next_check"], len(r["missed"]), len(r["false_alerts"])), (0, 1, 1))

    def test_wrong_store_is_a_failed_check_with_its_reason(self):
        r = run_replay([("2026-11-20T18-00", OTHER_STORE), ("2026-11-20T18-15", PAUSED)],
                       window("18:00", "18:15", [("18:10", "items_paused")]))
        self.assertEqual((r["verified_open_checks"], r["caught_by_next_check"], r["false_alerts"]), (1, 1, []))
        self.assertEqual(r["failed_checks"], ["2026-11-20T18:00:00 wrong_store"])

    def test_persistent_outage_is_one_alert(self):
        r = run_replay([("2026-11-20T18-00", OFFLINE), ("2026-11-20T18-15", OFFLINE), ("2026-11-20T18-30", OFFLINE)],
                       [{"at": "2026-11-20T18:00", "code": "store_offline"},
                        {"at": "2026-11-20T18:00", "code": "items_paused"}])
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

    def test_quiet_spell_is_one_incident(self):
        r = run_replay([(f"2026-11-20T18-{m:02d}", DASH) for m in (0, 15, 30, 45)],
                       window("18:00", "18:45", [("18:00", "quiet")]), {"fri-18": 200})
        self.assertEqual((r["caught_by_next_check"], r["false_alerts"]), (1, []))

    def test_quiet_without_baseline_for_that_hour_is_not_evaluable(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-15", DASH)],
                       window("18:00", "18:15", [("18:10", "quiet")]), {"sat-17": 100})
        self.assertEqual((r["incidents"], len(r["unevaluable"]), r["missed"]), (0, 1, []))

    def test_baseline_must_be_numbers(self):
        with self.assertRaises(ValueError):
            run_replay([("2026-11-20T18-00", DASH)], [], {"fri-18": "lots"})

    def test_timezone_offset_in_staff_log(self):
        r = run_replay([("2026-11-20T18-15", PAUSED)], window("18:00", "18:15", [("18:10+01:00", "items_paused")]))
        self.assertEqual(r["caught_by_next_check"], 1)

    def test_quiet_detected_on_each_of_seven_days(self):
        # Detection only: one capture a day, so this says nothing about check reliability.
        days = [datetime(2026, 11, 16) + timedelta(days=i) for i in range(7)]
        quiet = DASH.replace("Orders today: 31", "Orders today: 3")
        samples = [(d.strftime("%Y-%m-%dT19-00"), quiet) for d in days]
        log = {"incidents": [{"at": d.strftime("%Y-%m-%dT19:00"), "code": "quiet"} for d in days]}
        baseline = {f"{d.strftime('%a').lower()}-19": 40 for d in days}
        self.assertEqual(run_replay(samples, log, baseline)["caught_by_next_check"], 7)
        without = run_replay(samples, log)
        self.assertEqual((without["caught_by_next_check"], len(without["unevaluable"]), without["missed"]), (0, 7, []))

    def test_complete_synthetic_week(self):
        """Every scheduled check for a week, with known gaps, failures and incidents."""
        start = datetime(2026, 11, 16, 10, 0)            # Monday; open 10:00-23:00 every day
        slots = [start + timedelta(days=d, minutes=15 * i) for d in range(7) for i in range(52)]
        at = {s: DASH for s in slots}

        def day(d, hhmm):
            h, m = map(int, hhmm.split(":"))
            return datetime(2026, 11, 16 + d, h, m)

        def span(d, a, b, body):
            t = day(d, a)
            while t <= day(d, b):
                at[t] = body
                t += timedelta(minutes=15)

        span(1, "13:15", "14:00", PAUSED)                # Tue: item paused 13:07
        span(2, "15:00", "16:00", LOGIN)                 # Wed: signed out for five checks
        span(3, "20:30", "20:45", OFFLINE_ONLY)          # Thu: tablet offline 20:20
        at[day(4, "11:00")] = OTHER_STORE                # Fri: one reading of the wrong store
        span(5, "12:30", "13:00", PAUSED)                # Sat: item paused 12:05, next check missing
        gaps = [day(0, "10:00"), day(0, "18:00"), day(1, "10:15"), day(2, "21:00"), day(3, "11:30"),
                day(4, "19:45"), day(5, "22:45"), day(6, "10:00"), day(6, "17:15"), day(6, "22:30"),
                day(5, "12:15")]
        for g in gaps:
            del at[g]
        log = {"from": "2026-11-16T10:00", "to": "2026-11-22T22:45", "incidents": [
            {"at": "2026-11-17T13:07", "code": "items_paused", "item": "Falafel wrap"},
            {"at": "2026-11-19T20:20", "code": "store_offline"},
            {"at": "2026-11-21T12:05", "code": "items_paused", "item": "Falafel wrap"}]}
        r = run_replay([(t.strftime("%Y-%m-%dT%H-%M"), body) for t, body in at.items()], log)
        self.assertEqual(r["scheduled_open_checks"], 364)
        self.assertEqual(len(r["missing_slots"]), 11)
        self.assertEqual(len(r["failed_checks"]), 6)     # five signed out, one wrong store
        self.assertEqual(r["verified_open_checks"], 347)
        self.assertAlmostEqual(r["readable_share"], 347 / 364)
        self.assertEqual((r["incidents"], r["caught_by_next_check"], len(r["caught_late"]), r["missed"]),
                         (3, 2, 1, []))
        self.assertEqual(r["false_alerts"], [])

    def test_capture_exactly_five_minutes_late_counts(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-20", PAUSED)],
                       window("18:00", "18:15", [("18:14", "items_paused")]))
        self.assertEqual((r["verified_open_checks"], r["caught_by_next_check"]), (2, 1))

    def test_problem_alerted_before_the_staff_log_counts_as_caught(self):
        r = run_replay([("2026-11-20T17-45", OFFLINE_ONLY), ("2026-11-20T18-00", OFFLINE_ONLY)],
                       window("18:00", "18:00", [("18:00", "store_offline")]))
        self.assertEqual((r["caught_by_next_check"], r["missed"]), (1, []))

    def test_incident_near_closing_is_scored_at_the_next_opening(self):
        r = run_replay([("2026-11-20T22-45", DASH), ("2026-11-21T10-00", OFFLINE_ONLY)],
                       {"from": "2026-11-20T22:45", "to": "2026-11-21T10:00",
                        "incidents": [{"at": "2026-11-20T22:50", "code": "store_offline"}]})
        self.assertEqual((r["caught_by_next_check"], r["false_alerts"]), (1, []))

    def test_outage_on_both_sides_of_closing_is_two_incidents(self):
        r = run_replay([("2026-11-20T22-45", OFFLINE_ONLY), ("2026-11-21T10-00", OFFLINE_ONLY)],
                       {"from": "2026-11-20T22:45", "to": "2026-11-21T10:00",
                        "incidents": [{"at": "2026-11-20T22:45", "code": "store_offline"},
                                      {"at": "2026-11-21T10:00", "code": "store_offline"}]})
        self.assertEqual((r["caught_by_next_check"], r["missed"]), (2, []))

    def test_offline_while_closed_is_not_scored(self):
        r = run_replay([("2026-11-20T22-45", DASH), ("2026-11-21T10-00", DASH)],
                       {"from": "2026-11-20T22:45", "to": "2026-11-21T10:00",
                        "incidents": [{"at": "2026-11-21T02:00", "code": "store_offline"}]})
        self.assertEqual((r["incidents"], len(r["outside_hours"]), r["missed"]), (0, 1, []))

    def test_late_limit_counts_from_the_next_check(self):
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T19-10", OFFLINE_ONLY)],
                       window("18:00", "19:15", [("18:01", "store_offline")]))
        self.assertEqual((len(r["caught_late"]), r["false_alerts"]), (1, []))

    def test_one_alert_naming_two_items_matches_both(self):
        two = PAUSED.replace("items (1)", "items (2)").rstrip() + "\n- Soup"
        r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-15", two)],
                       window("18:00", "18:15", [("18:10", "items_paused", {"item": "Soup"}),
                                                 ("18:10", "items_paused", {"item": "Falafel wrap"})]))
        self.assertEqual((r["caught_by_next_check"], r["missed"]), (2, []))

    def test_baseline_needs_two_digit_hours_and_finite_numbers(self):
        for bad in ({"fri-9": 20}, {"fri-18": float("nan")}, {"fri-18": float("inf")}):
            with self.assertRaises(ValueError):
                run_replay([("2026-11-20T18-00", DASH)], [], bad)

    def outage_at_18_06(self, incidents):
        return run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-06", OFFLINE_ONLY),
                           ("2026-11-20T18-15", OFFLINE_ONLY)], window("18:00", "18:15", incidents))

    def test_staff_entry_before_or_after_the_alert_uses_it_once(self):
        for logged in ("18:05", "18:10"):
            r = self.outage_at_18_06([(logged, "store_offline")])
            self.assertEqual((r["caught_by_next_check"], r["false_alerts"]), (1, []), logged)

    def test_two_staff_entries_cannot_share_one_alert(self):
        r = self.outage_at_18_06([("18:05", "store_offline"), ("18:10", "store_offline")])
        self.assertEqual((r["caught_by_next_check"], len(r["missed"]), r["false_alerts"]), (1, 1, []))

    def test_scheduled_alert_logged_later_by_staff_is_not_also_false(self):
        r = run_replay([("2026-11-20T18-00", OFFLINE_ONLY), ("2026-11-20T18-15", OFFLINE_ONLY)],
                       window("18:00", "18:15", [("18:03", "store_offline")]))
        self.assertEqual((r["caught_by_next_check"], r["false_alerts"]), (1, []))

    def test_pre_window_alert_still_active_credits_one_entry_only(self):
        r = run_replay([("2026-11-20T17-45", OFFLINE_ONLY), ("2026-11-20T18-00", OFFLINE_ONLY)],
                       window("18:00", "18:00", [("18:00", "store_offline"), ("18:00", "store_offline")]))
        self.assertEqual((r["caught_by_next_check"], len(r["missed"])), (1, 1))

    def test_named_and_generic_entries_share_a_two_item_alert_in_any_order(self):
        two = PAUSED.replace("items (1)", "items (2)").rstrip() + "\n- Soup"
        entries = [("18:05", "items_paused"), ("18:10", "items_paused", {"item": "Soup"})]
        for log in (entries, entries[::-1]):
            r = run_replay([("2026-11-20T18-00", DASH), ("2026-11-20T18-15", two)], window("18:00", "18:15", log))
            self.assertEqual((r["caught_by_next_check"], r["missed"]), (2, []))

    def test_matching_does_not_depend_on_hash_seed(self):
        import os, sys
        code = ("from tests.test_watch import *\n"
                "two = PAUSED.replace('items (1)', 'items (2)').rstrip() + '\\n- Soup'\n"
                "r = run_replay([('2026-11-20T18-00', DASH), ('2026-11-20T18-15', two)],"
                " window('18:00', '18:15', [('18:05', 'items_paused'), ('18:10', 'items_paused', {'item': 'Soup'})]))\n"
                "print(r['caught_by_next_check'], r['missed'])")
        results = {subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, capture_output=True, text=True,
                                  env={**os.environ, "PYTHONHASHSEED": str(seed)}).stdout.strip()
                   for seed in range(10)}
        self.assertEqual(results, {"2 []"})

    def test_bad_folders_raise(self):
        with self.assertRaises(FileNotFoundError):
            replay(Path("/nonexistent/folder"), WS)
        with self.assertRaises(ValueError):
            run_replay([])


class Audit(unittest.TestCase):
    def records(self, readings):
        with tempfile.TemporaryDirectory() as d:
            log = AuditLog(Path(d) / "audit.jsonl")
            for t in readings:
                o = read(t)
                log.write(FRIDAY_EVENING, o, evaluate(o, WS, FRIDAY_EVENING), WS)
            raw = log.path.read_text()
        return raw, [json.loads(line) for line in raw.splitlines()]

    def test_failed_checks_are_logged_as_reason_codes(self):
        raw, recs = self.records([LOGIN, PAUSED])
        self.assertEqual([r["verified"] for r in recs], [False, True])
        self.assertEqual((recs[0]["reason"], recs[0]["alerts"]), ("login_form", ["login_expired"]))
        self.assertNotIn("wolt-store-id", raw)

    def test_another_venues_data_never_reaches_the_log(self):
        raw, recs = self.records([OTHER_STORE])
        self.assertEqual(recs[0]["reason"], "wrong_store")
        for value in ("Other Venue", "other-store-12345", "Falafel", "orders_today", "4.6"):
            self.assertNotIn(value, raw)


@unittest.skipUnless(shutil.which("git") and (ROOT / ".git").exists(), "needs a git checkout")
class GitIgnore(unittest.TestCase):
    def ignored(self, path):
        return subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT).returncode == 0

    def test_private_paths_are_ignored(self):
        for p in ("workspace.json", "browser/sites.md", "browser/captures/2026-11-20T18-00.txt",
                  "prices/online.json", "brandkit/references/logo.png", "brandkit/palette.json",
                  "final/social/posts.json", "final/social/2026-12-01_18-00-00.jpg", "logs/audit.jsonl",
                  "captures/wolt/incidents.json", "temp/draft.txt", ".env.local"):
            self.assertTrue(self.ignored(p), p)

    def test_public_examples_are_tracked(self):
        for p in ("workspace.example.json", "browser/learnings.md", "browser/sites.example.md",
                  "brandkit/README.md", "brandkit/palette.example.json", "prices/online.example.json",
                  "final/social/posts.example.json", "tests/fixtures/wolt/incidents.json",
                  "tests/fixtures/wolt/2026-11-20T18-00_ok.txt"):
            self.assertFalse(self.ignored(p), p)


if __name__ == "__main__":
    unittest.main()
