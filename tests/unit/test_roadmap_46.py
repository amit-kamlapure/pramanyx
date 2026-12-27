"""Run directly with .venv/bin/python -I -S -B tests/unit/test_roadmap_46.py."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class TestCollab46(unittest.TestCase):
    """Exercise all four backend processes once. Pin expected counts independently of the fixture."""

    @classmethod
    def setUpClass(cls):
        script = Path(__file__).resolve().parents[2] / "scripts/verify_roadmap_46.py"
        with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="test-46-") as folder:
            env = dict(PATH="/usr/bin:/bin", HOME=folder, TMPDIR=folder, PRAMANYX_SKIP_DOTENV="1",
                       PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled")
            result = subprocess.run([sys.executable, "-I", "-S", "-B", str(script)], env=env, cwd=folder,
                                    check=True, timeout=780, text=True, stdout=subprocess.PIPE)
        cls.rows = {}
        for line in result.stdout.splitlines():
            row = json.loads(line)
            print(line)
            key = row["stage"], row.get("team")
            if key in cls.rows:
                raise AssertionError(f"Duplicate stage {key}")
            cls.rows[key] = row

    def test_partial_read_and_followed_exception(self):
        self.assertEqual(len(self.rows), 10)
        for team, expected in (("Dispatch", (45, 20, False, 27)), ("Returns", (7, 3, True, 1))):
            with self.subTest(team=team):
                start = self.rows["desktop", team]
                resume = self.rows["mobile", team]
                self.assertEqual((start["incoming"], start["read"], start["muted"], resume["eligible"]), expected)
                self.assertEqual(start["arrivals"], 2)
                self.assertEqual(resume["unread"], resume["eligible"])

    def test_full_search_pagination_and_negative_controls(self):
        for team, count, pages in (("Dispatch", 48, [40, 8]), ("Returns", 10, [10])):
            row = self.rows["mobile", team]
            self.assertEqual((row["authored"], row["found"], row["pages"]), (count, count, pages))
            self.assertEqual((row["foreign_hits"], row["old_wording_hits"]), (0, 0))

    def test_stale_device_and_separate_channel_positions(self):
        for team in ("Dispatch", "Returns"):
            row = self.rows["reconnect", team]
            self.assertFalse(row["stale_advanced"])
            self.assertEqual((row["pending"], row["remaining_after_updates"]), (2, 1))

    def test_characterize_correction_after_read(self):
        for team in ("Dispatch", "Returns"):
            row = self.rows["reconnect", team]
            self.assertEqual((row["correction_search_hits"], row["correction_unread"]), (1, 0))

    def test_general_name_and_display_title_substring(self):
        for team in ("Dispatch", "Returns"):
            row = self.rows["reconnect", team]
            self.assertEqual((row["general_filter_hits"], row["team_filter_hits"]), (1, 2))

    def test_search_beyond_discussion_limit(self):
        row = self.rows["boundary", None]
        self.assertEqual((row["stored"], row["visible"], row["omitted"]), (5001, 5000, 1))
        self.assertTrue(row["sparse_limited"])
        self.assertEqual((row["omitted_exact_hits"], row["omitted_unread_hits"]), (1, 1))
        self.assertEqual((row["search_ids"], row["pages"], row["final_page"]), (5001, 126, 1))

    def test_timestamp_ties_and_reader_projection(self):
        row = self.rows["consistency", None]
        self.assertEqual((row["tied"], row["pages"]), (81, [40, 40, 1]))
        self.assertEqual(row["projected"], 1)

    def test_omitted_root_reply_and_reader_actions(self):
        row = self.rows["open", None]
        self.assertEqual((row["root_count"], row["reply_count"], row["thread_size"]), (5001, 5002, 2))
        self.assertEqual((row["saved"], row["followed"], row["read"]), (1, 1, True))

    def test_current_room_scope_and_projection(self):
        row = self.rows["targets", None]
        self.assertEqual((row["private_current"], row["mission_views"]), (1, 2))
        self.assertFalse(row["binding_visible"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
