"""`slugify` in `book_extract.py` gives a clean, non-empty ASCII slug for any book title."""
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "book_extract.py"
spec = importlib.util.spec_from_file_location("book_extract", SCRIPT)
book_extract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(book_extract)
slugify = book_extract.slugify

VALID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class Slugify(unittest.TestCase):
    def test_german_umlauts_and_sharp_s_are_transliterated(self):
        self.assertEqual(slugify("Die Kunst des Krieges: Über Größe und Mäßigung"), "die-kunst-des-krieges-ueber-groesse-und-maessigung")
        self.assertEqual(slugify("Schöne Grüße aus Köln"), "schoene-gruesse-aus-koeln")

    def test_other_latin_accents_lose_their_marks(self):
        self.assertEqual(slugify("L'Étranger à Paris, año"), "l-etranger-a-paris-ano")

    def test_arabic_title_gives_a_valid_stable_slug(self):
        slug = slugify("فن الحرب")
        self.assertRegex(slug, VALID)
        self.assertTrue(slug.startswith("book-"))
        self.assertEqual(slug, slugify("فن الحرب"))
        self.assertNotEqual(slug, slugify("كليلة ودمنة"))

    def test_japanese_title_gives_a_valid_slug(self):
        self.assertRegex(slugify("五輪書"), VALID)

    def test_english_titles_are_unchanged(self):
        self.assertEqual(slugify("The Quiet Harbor"), "the-quiet-harbor")

    def test_empty_title_falls_back_to_book(self):
        self.assertEqual(slugify(""), "book")
        self.assertEqual(slugify("  "), "book")

    def test_extract_creates_a_folder_for_an_arabic_file_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp).resolve()
            source = home / "فن الحرب.txt"
            source.write_text("كلمات " * 50, encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
            env.update(HOME=str(home), USERPROFILE=str(home), PYTHONIOENCODING="utf-8")
            done = subprocess.run([sys.executable, str(SCRIPT), "extract", str(source), "--out", str(home / "work")],
                                  cwd=home, env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, 0, done.stderr)
            result = json.loads(done.stdout.strip().splitlines()[-1])
            self.assertRegex(result["slug"], VALID)
            self.assertTrue(pathlib.Path(result["work"]).is_dir())


if __name__ == "__main__":
    unittest.main()
