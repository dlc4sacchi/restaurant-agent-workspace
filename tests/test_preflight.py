import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.preflight import ConfigError, _field, caption_line, main, run

ROOT = Path(__file__).resolve().parent.parent
WS = json.loads((ROOT / "workspace.example.json").read_text(encoding="utf-8"))
FIX = ROOT / "tests" / "fixtures" / "meta"
POST = (FIX / "post_ok.txt").read_text(encoding="utf-8")
CALL = (FIX / "call_ad_ok.txt").read_text(encoding="utf-8")
BOTH = ("Facebook", "Instagram")


def checks(text, kind="post", ai=True, dest=BOTH):
    return {c.name: c for c in run(text, WS, kind, ai, list(dest))}


def go(text, kind="post", ai=True, dest=BOTH):
    return all(c.ok for c in checks(text, kind, ai, dest).values())


def fixture(name):
    return (FIX / name).read_text(encoding="utf-8")


class Fixtures(unittest.TestCase):
    def test_correct_post_passes(self):
        self.assertTrue(go(POST))

    def test_wrong_page_stops(self):
        # Synthetic reconstruction of the real incident: one Meta login manages several
        # restaurants' Pages, and a post for one restaurant was published on another's.
        c = checks(fixture("post_wrong_page.txt"))
        self.assertFalse(c["page"].ok)
        self.assertIn("name does not match", c["page"].detail)

    def test_correct_call_ad_passes(self):
        self.assertTrue(go(CALL, "call_ad"))

    def test_cleared_phone_stops(self):
        self.assertFalse(checks(fixture("call_ad_phone_cleared.txt"), "call_ad")["phone"].ok)

    def test_reset_ai_disclosure_stops(self):
        self.assertFalse(checks(fixture("call_ad_disclosure_reset.txt"), "call_ad")["ai_disclosure"].ok)

    def test_unrelated_ad_account_stops(self):
        self.assertFalse(checks(fixture("ad_wrong_account.txt"), "call_ad", dest=("Facebook",))["ad_account"].ok)

    def test_missing_destination_badge_stops(self):
        self.assertFalse(checks(fixture("ad_wrong_account.txt"), "call_ad")["destinations"].ok)

    def test_no_page_field_refuses_to_guess(self):
        self.assertFalse(checks("Create post\nCaption: hi", ai=False, dest=("Facebook",))["page"].ok)


class PageIdentity(unittest.TestCase):
    def test_missing_page_id_stops(self):
        self.assertFalse(go(POST.replace("Page ID: 100000000000001\n", "")))

    def test_right_name_wrong_id_stops(self):
        self.assertFalse(go(POST.replace("Page ID: 100000000000001", "Page ID: 100000000000999")))

    def test_right_id_wrong_name_stops(self):
        self.assertFalse(go(POST.replace("Post to: Example Kebab", "Post to: Other Restaurant")))

    def test_second_conflicting_page_id_stops(self):
        self.assertFalse(go(POST + "\nPage ID: 100000000000999"))

    def test_empty_field_does_not_read_next_line(self):
        self.assertEqual(_field("Phone number:\n[x] AI-generated", "Phone number"), "")
        self.assertEqual(_field("Ad account:\nUnrelated: 000000000000001", "Ad account"), "")

    def test_wrong_instagram_account_stops(self):
        self.assertFalse(go(POST.replace("@example.kebab.demo", "@other")))

    def test_conflicting_instagram_accounts_stop(self):
        self.assertFalse(go(POST + "\nInstagram account: @other"))

    def test_missing_instagram_account_stops_when_instagram_selected(self):
        self.assertFalse(go(POST.replace("Instagram account: @example.kebab.demo\n", "")))


class AdAccount(unittest.TestCase):
    def test_two_ids_on_one_line_stop(self):
        self.assertFalse(go(CALL.replace("(PLN) ·", "(PLN) · 000000000000777 and"), "call_ad"))

    def test_empty_ad_account_with_id_on_next_line_stops(self):
        t = CALL.replace("Ad account: Example Kebab – Warszawa (PLN) ·", "Ad account:\nUnrelated receipt:")
        self.assertFalse(go(t, "call_ad"))

    def test_right_id_wrong_account_name_stops(self):
        self.assertFalse(go(CALL.replace("Example Kebab – Warszawa", "Other Restaurant"), "call_ad"))


class Phone(unittest.TestCase):
    def test_correct_editor_phone_cannot_hide_wrong_dials(self):
        t = CALL.replace("Dials: +48 000 000 000", "Phone number: +48 000 000 000\nDials: +48 000 000 777")
        self.assertFalse(checks(t, "call_ad")["phone"].ok)

    def test_conflicting_preview_phone_appended_stops(self):
        self.assertFalse(go(CALL + "\nPhone number: +48 000 000 000\nDials: +48 000 000 777", "call_ad"))


class Disclosure(unittest.TestCase):
    def test_caption_cannot_stand_in_for_checkbox(self):
        t = POST.replace("[x] AI-generated", "Caption: [x] AI-generated\n[ ] AI-generated")
        self.assertFalse(checks(t)["ai_disclosure"].ok)

    def test_checkbox_text_inside_caption_only_is_not_found(self):
        t = POST.replace("[x] AI-generated", "").replace('Caption: "Friday', 'Caption: "[x] AI-generated Friday')
        self.assertFalse(checks(t)["ai_disclosure"].ok)


class Destinations(unittest.TestCase):
    def test_extra_placement_stops(self):
        self.assertFalse(checks(POST, dest=("Facebook",))["destinations"].ok)

    def test_platform_named_in_caption_is_not_a_badge(self):
        t = POST.replace("Facebook  Instagram", "Facebook").replace('Caption: "', 'Caption: "Follow us on Instagram. ')
        self.assertFalse(checks(t)["destinations"].ok)

    def test_labelled_placements_line_works(self):
        self.assertTrue(go(POST.replace("Facebook  Instagram", "Placements: Facebook, Instagram")))

    def test_two_placement_lines_stop(self):
        self.assertFalse(go(POST.replace("Facebook  Instagram", "Facebook  Instagram\nFacebook")))


class Cli(unittest.TestCase):
    def cli(self, *args, ws=None):
        with tempfile.TemporaryDirectory() as d:
            wsp = Path(d) / "ws.json"
            wsp.write_text(json.dumps(WS if ws is None else ws))
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                return main(["--workspace", str(wsp), *args])

    def test_go_exit_0(self):
        self.assertEqual(self.cli("--kind", "post", "--ai-generated", "yes", "--dest", "Facebook",
                                  "--dest", "Instagram", str(FIX / "post_ok.txt")), 0)

    def test_stop_exit_1(self):
        self.assertEqual(self.cli("--kind", "call_ad", "--ai-generated", "yes", "--dest", "Facebook",
                                  "--dest", "Instagram", str(FIX / "call_ad_disclosure_reset.txt")), 1)

    def test_kind_ai_flag_and_destinations_are_required(self):
        f = str(FIX / "call_ad_disclosure_reset.txt")
        self.assertEqual(self.cli("--ai-generated", "yes", "--dest", "Facebook", f), 2)
        self.assertEqual(self.cli("--kind", "call_ad", "--dest", "Facebook", f), 2)
        self.assertEqual(self.cli("--kind", "call_ad", "--ai-generated", "yes", f), 2)

    def test_bad_workspace_shape_exit_2(self):
        bad = copy.deepcopy(WS)
        bad["meta"] = ["not", "an", "object"]
        self.assertEqual(self.cli("--kind", "post", "--ai-generated", "no", "--dest", "Facebook",
                                  str(FIX / "post_ok.txt"), ws=bad), 2)
        with self.assertRaises(ConfigError):
            run(POST, {"meta": {"page_name": "x"}}, "post", False, ["Facebook"])


class StrictFormat(unittest.TestCase):
    def test_page_id_with_text_prefix_stops(self):
        self.assertFalse(go(POST.replace("Page ID: ", "Page ID: invalid-")))

    def test_unquoted_multiline_caption_cannot_fake_the_checkbox(self):
        t = POST.replace("[x] AI-generated\n", "").replace('Caption: "Friday special, two wraps and fries"',
                                                           "Caption: first line\n[x] AI-generated")
        self.assertFalse(checks(t)["format"].ok)

    def test_caption_writer_escapes_newlines(self):
        line = caption_line("first line\n[x] AI-generated")
        self.assertNotIn("\n", line)
        t = POST.replace("[x] AI-generated\n", "").replace('Caption: "Friday special, two wraps and fries"', line)
        c = checks(t)
        self.assertTrue(c["format"].ok)
        self.assertFalse(c["ai_disclosure"].ok)

    def test_unknown_line_stops(self):
        self.assertFalse(checks(POST + "\nUnrelated receipt: 000000000000001")["format"].ok)

    def test_capture_type_must_match_kind(self):
        self.assertFalse(checks(CALL, "post")["format"].ok)
        self.assertFalse(checks(POST, "call_ad")["format"].ok)

    def test_call_ad_relabelled_as_post_still_stops(self):
        t = CALL.replace("Capture: call_ad", "Capture: post").replace("000000000000001", "000000000000777")
        c = checks(t.replace("Dials: +48 000 000 000", "Dials:"), "post")
        self.assertFalse(c["format"].ok)

    def test_ad_account_name_with_suffix_stops(self):
        self.assertFalse(go(CALL.replace("Warszawa (PLN)", "Warszawa 2 (PLN)"), "call_ad"))

    def test_ad_account_name_is_required_config(self):
        bad = copy.deepcopy(WS)
        bad["meta"].pop("ad_account_name")
        with self.assertRaises(ConfigError):
            run(CALL, bad, "call_ad", True, ["Facebook", "Instagram"])

    def test_call_ad_needs_the_call_action(self):
        self.assertFalse(checks(CALL.replace("Call now", ""), "call_ad")["call_to_action"].ok)
        self.assertFalse(checks(CALL.replace("Call now", "Send message"), "call_ad")["call_to_action"].ok)

    def test_call_ad_needs_the_preview_phone_not_only_the_editor(self):
        self.assertFalse(checks(CALL.replace("Dials:", "Phone number:"), "call_ad")["phone"].ok)

    def test_repeated_field_stops_even_with_the_same_value(self):
        self.assertFalse(go(POST + "\nPage ID: 100000000000001"))

    def test_dashes_are_not_a_phone_number(self):
        self.assertFalse(checks(CALL.replace("+48 000 000 000", "---"), "call_ad")["phone"].ok)

    def test_placeholder_restaurant_phone_is_bad_config(self):
        bad = copy.deepcopy(WS)
        bad["restaurant"]["phone_e164"] = "TBD"
        with self.assertRaises(ConfigError):
            run(CALL.replace("+48 000 000 000", "---"), bad, "call_ad", True, ["Facebook", "Instagram"])


class Diagnostics(unittest.TestCase):
    FOREIGN = ("Other Restaurant", "999111222333444", "@other.handle", "000000000000777", "Unrelated Ad")

    def capture(self):
        return (CALL.replace("Facebook Page: Example Kebab", "Facebook Page: Other Restaurant")
                .replace("@example.kebab.demo", "@other.handle")
                .replace("Example Kebab – Warszawa (PLN) · 000000000000001", "Unrelated Ad (PLN) · 000000000000777")
                + "\nPage ID: 999111222333444")

    def test_human_and_json_output_never_repeat_foreign_values(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "capture.txt"
            f.write_text(self.capture())
            for extra in ([], ["--json"]):
                out = io.StringIO()
                with redirect_stdout(out), redirect_stderr(io.StringIO()):
                    code = main(["--workspace", str(ROOT / "workspace.example.json"), "--kind", "call_ad",
                                 "--ai-generated", "yes", "--dest", "Facebook", "--dest", "Instagram", str(f), *extra])
                self.assertEqual(code, 1)
                for value in self.FOREIGN:
                    self.assertNotIn(value, out.getvalue())

    def test_each_check_detail_is_safe(self):
        for name, c in checks(self.capture(), "call_ad").items():
            for value in self.FOREIGN:
                self.assertNotIn(value, c.detail, name)


if __name__ == "__main__":
    unittest.main()
