"""`book_extract.py` find, auto-resolve, batching and digest, run as a real subprocess on a fake home folder."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "book_extract.py"


class FindBook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name).resolve()
        for name in ("Downloads", "Desktop", "Documents"):
            (self.home / name).mkdir()

    def book(self, relative: str, text: str = "words " * 20) -> pathlib.Path:
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home))
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.home, env=env,
                              capture_output=True, encoding="utf-8", timeout=60)

    def test_one_match_prints_its_path_ignoring_case_and_punctuation(self):
        wanted = self.book("Downloads/The_Art-of WAR - Sun TZU.pdf")
        self.book("Downloads/Deep Work.epub")
        result = self.run_script("find", "art of war")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, str(wanted)), result.stderr)

    def test_searches_desktop_and_subfolders_of_documents(self):
        desktop = self.book("Desktop/Atomic Habits.md")
        nested = self.book("Documents/books/old/Deep Work.TXT")
        self.assertEqual(self.run_script("find", "atomic").stdout.strip(), str(desktop))
        self.assertEqual(self.run_script("find", "deep work").stdout.strip(), str(nested))

    def test_several_matches_are_listed_and_none_is_picked(self):
        first = self.book("Downloads/Deep Work.pdf")
        second = self.book("Documents/Deep Work notes.md")
        third = self.book("Desktop/Deep Work summary.txt")
        result = self.run_script("find", "work deep")
        self.assertEqual(result.returncode, 2, result.stderr)
        for path in (first, second, third):
            self.assertIn(str(path), result.stdout)
        self.assertIn("3 files match", result.stdout)

    def test_an_exact_name_beats_longer_names(self):
        wanted = self.book("Downloads/Deep Work.pdf")
        self.book("Documents/Deep Work notes.md")
        self.assertEqual(self.run_script("find", "deep work").stdout.strip(), str(wanted))
        self.assertEqual(self.run_script("find", "Deep Work.pdf").stdout.strip(), str(wanted))

    def test_no_match_and_other_file_types_and_hidden_folders(self):
        self.book("Downloads/Deep Work.docx")
        self.book("Documents/.cache/Deep Work.md")
        self.book("Documents/app/node_modules/pkg/Deep Work.md")
        self.book("elsewhere/Deep Work.pdf")
        result = self.run_script("find", "deep work")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No book file matches", result.stderr)

    def test_a_query_without_letters_or_digits_matches_nothing(self):
        self.book("Downloads/Deep Work.pdf")
        self.assertEqual(self.run_script("find", " - ").returncode, 1)

    def test_arabic_file_names_print_intact(self):
        wanted = self.book("Downloads/الهندسة الاجتماعية.pdf")
        result = self.run_script("find", "الهندسة")
        self.assertEqual(result.stdout.strip(), str(wanted), result.stderr)

    def test_extract_resolves_a_name(self):
        wanted = self.book("Downloads/Deep Work.txt")
        result = self.run_script("extract", "deep work", "--out", str(self.home / "out"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["source"], str(wanted))

    def test_extract_prefers_an_existing_path_over_searching(self):
        self.book("Downloads/Deep Work.txt")
        given = self.book("elsewhere/Deep Work.txt")
        result = self.run_script("extract", str(given), "--out", str(self.home / "out"))
        self.assertEqual(json.loads(result.stdout)["source"], str(given), result.stderr)

    def test_extract_stops_on_several_matches(self):
        self.book("Downloads/Deep Work.pdf")
        self.book("Documents/Deep Work.epub")
        result = self.run_script("extract", "deep work", "--out", str(self.home / "out"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("2 files match", result.stdout)
        self.assertFalse((self.home / "out").exists())


class Batches(unittest.TestCase):
    setUp = FindBook.setUp
    book = FindBook.book
    run_script = FindBook.run_script

    def extract(self, text: str) -> tuple[dict, pathlib.Path]:
        source = self.book("Downloads/Big Book.md", text)
        out = self.home / "out"
        result = self.run_script("extract", str(source), "--out", str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        out = pathlib.Path(json.loads(result.stdout)["work"])
        return json.loads((out / "manifest.json").read_text(encoding="utf-8")), out

    def check_cap(self, manifest: dict, out: pathlib.Path) -> list[str]:
        words = []
        for batch in manifest["batches"]:
            text = (out / batch["file"]).read_text(encoding="utf-8")
            self.assertEqual(batch["tokens"], int(len(text.split()) * 1.35))
            self.assertLessEqual(batch["tokens"], 25_000)
            self.assertLessEqual(max(map(len, text.splitlines())), 1000)
            words += [w for line in text.splitlines() if not line.startswith("=== ") for w in line.split()]
        return words

    @staticmethod
    def chapter(n: int, paragraphs: int, words: int = 500) -> str:
        body = "\n\n".join(" ".join(f"c{n}p{p}w{w}." for w in range(words)) for p in range(paragraphs))
        return f"# Chapter {n}\n\n{body}\n\n"

    def test_chapters_group_into_ordered_batches_under_the_cap(self):
        manifest, out = self.extract("".join(self.chapter(n, 16) for n in range(1, 6)))  # 5 x 8,000 words
        self.assertEqual([b["file"] for b in manifest["batches"]],
                         [f"batches/batch_{n:02d}.txt" for n in (1, 2, 3)])
        self.assertEqual([b["chapters"] for b in manifest["batches"]], [[1, 2], [3, 4], [5]])
        self.assertEqual(len(self.check_cap(manifest, out)), 40_000)

    def test_an_oversized_chapter_splits_at_paragraphs(self):
        manifest, out = self.extract(self.chapter(1, 90) + self.chapter(2, 2))  # 45,000 words in one chapter
        self.assertEqual([b["chapters"] for b in manifest["batches"]], [[1], [1], [1, 2]])
        words = self.check_cap(manifest, out)
        self.assertEqual(words, [f"c{n}p{p}w{w}." for n, count in ((1, 90), (2, 2)) for p in range(count) for w in range(500)])
        for batch in manifest["batches"]:
            text = (out / batch["file"]).read_text(encoding="utf-8")
            body = [line for line in text.split("\n\n") if not line.startswith("=== ")]
            self.assertTrue(all("w0." in para.split()[0] for para in body))  # every block starts a paragraph

    def test_a_wall_of_text_still_splits_without_losing_words(self):
        sentences = " ".join(f"s{n} " + "word " * 18 + "end." for n in range(2500))  # 50,000 words, no breaks
        manifest, out = self.extract(sentences)
        words = self.check_cap(manifest, out)
        self.assertEqual(" ".join(words).split(), sentences.split())
        manifest, out = self.extract("x " * 40_000)  # not even a full stop
        self.assertEqual(len(self.check_cap(manifest, out)), 40_000)

    def test_a_second_run_drops_stale_batches(self):
        self.extract(self.chapter(1, 90))
        manifest, out = self.extract(self.chapter(1, 4))
        self.assertEqual(len(manifest["batches"]), 1)
        self.assertEqual([p.name for p in (out / "batches").iterdir()], ["batch_01.txt"])

    def test_manifest_stays_small_and_holds_no_book_text(self):
        manifest, out = self.extract("".join(self.chapter(n, 16) for n in range(1, 6)))
        raw = (out / "manifest.json").read_text(encoding="utf-8")
        self.assertLess(len(raw), 1600)
        self.assertNotIn("c1p0w0.", raw)
        self.assertEqual(manifest["chapters"][0], "1 Chapter 1")
        self.assertIn("1 Chapter 1", (out / "toc.txt").read_text(encoding="utf-8"))

    def test_digest_lists_one_line_per_note(self):
        folder = self.home / "net"
        folder.mkdir()
        (folder / "a-rule.md").write_text(
            "---\ntitle: A Rule\ntype: principle\npillar: core\n---\n# A Rule\n\n## L0 Abstract\nFirst line.\n"
            "Second line.\n\n## L1 Actionable Blueprint\n- secret step\n", encoding="utf-8")
        result = self.run_script("digest", str(folder))
        self.assertEqual(result.stdout.strip(), "a-rule | principle | core | A Rule | First line. Second line.", result.stderr)

if __name__ == "__main__":
    unittest.main()
