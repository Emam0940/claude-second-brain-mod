"""The Librarian's colour language: green reads and searches, amber edits and creates, red deletes."""
import pathlib
import re
import unittest

WEB = pathlib.Path(__file__).resolve().parents[1] / "web"
PAGE = (WEB / "index.html").read_text(encoding="utf-8")


def method(name: str) -> str:
    start = PAGE.index("  " + name + "(k, dt) {")
    return PAGE[start:PAGE.index("\n  }\n", start)]


class ActivityColours(unittest.TestCase):
    def test_tint_maps_each_action_to_one_colour(self):
        tint = re.search(r"tint: kind => (.+),\r?\n", PAGE).group(1)
        self.assertIn("kind === 'edit' || kind === 'create' ? LB.AMBER", tint)
        self.assertIn("kind === 'delete' ? LB.RED", tint)
        self.assertTrue(tint.rstrip().endswith("LB.GREEN"))

    def test_amber_is_the_golden_spark_amber(self):
        self.assertIn("AMBER: [251, 191, 36]", PAGE)

    def test_read_step_draws_beam_ripples_and_pulses_in_the_action_colour(self):
        body = method("readStep")
        self.assertIn("col = LB.tint(k.kind)", body)
        self.assertIn("this.fire(n, col)", body)
        self.assertIn("node: n, col }", body)
        self.assertNotIn("LB.GREEN", body)

    def test_editing_turns_the_orb_amber_and_reading_keeps_it_green(self):
        self.assertIn("this.colT = k.kind === 'edit' ? { g: 0, c: 1, r: 0 } : { g: 1, c: 0, r: 0 }", PAGE)
        self.assertRegex(PAGE, r"LB\.mix\(LB\.GREY, LB\.GREEN, [^)]+\)\), LB\.AMBER, ")

    def test_creates_and_library_edits_use_amber_not_cyan(self):
        self.assertNotIn("LB.CYAN", PAGE)
        self.assertIn("col = edit ? AMBER : GREEN", PAGE)

    def test_deletes_stay_red(self):
        self.assertIn("this.fire(n, LB.RED)", PAGE)


if __name__ == "__main__":
    unittest.main()
