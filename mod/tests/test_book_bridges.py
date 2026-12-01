"""Cross-book bridges: which pairs of Library books get a colored arc, and the substantive-overlap gate of `register --links`."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "book_extract.py"
_spec = importlib.util.spec_from_file_location("lens_server_bridges", ROOT / "mod" / "server.py")
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)


def book(slug: str, cluster: str, secondary=(), declared=(), notes: int = 10) -> dict:
    return {"slug": slug, "cluster": cluster, "secondary_clusters": list(secondary), "bridges": list(declared),
            "nodes": [{"id": f"n{i}.md"} for i in range(notes)]}


def pairs(rows: list) -> set:
    return {frozenset((r["source"], r["target"])) for r in rows}


def pair(a: str, b: str) -> frozenset:
    return frozenset((a, b))


class WhichBooksBridge(unittest.TestCase):
    def test_a_shared_foundation_bridges_even_when_no_cluster_carries_its_name(self):
        rows = server.book_bridges([book("art-of-war", "strategy", ["psychology"]), book("deep-work", "productivity", ["psychology"])])
        self.assertEqual(pairs(rows), {pair("art-of-war", "deep-work")})
        self.assertEqual((rows[0]["kind"], rows[0]["via"]), ("shared", ["psychology"]))

    def test_a_primary_cluster_listed_as_the_others_secondary_bridges(self):
        rows = server.book_bridges([book("thinking-in-systems", "systems-thinking"), book("art-of-war", "strategy", ["systems-thinking"])])
        self.assertEqual((rows[0]["kind"], rows[0]["via"]), ("direct", ["systems-thinking"]))

    def test_unrelated_books_do_not_bridge(self):
        rows = server.book_bridges([book("art-of-war", "strategy", ["psychology"]), book("clean-code", "engineering"),
                                    book("deep-work", "productivity", ["neuroscience"])])
        self.assertEqual(rows, [])

    def test_books_in_one_cluster_never_bridge(self):
        rows = server.book_bridges([book("art-of-war", "strategy", ["psychology"]), book("on-war", "strategy", ["psychology"])])
        self.assertEqual(rows, [])

    def test_a_declared_bridge_needs_no_shared_discipline_and_keeps_its_reason(self):
        declared = [{"book": "deep-work", "via": "decision-making", "reason": "Both treat attention as the scarce resource."}]
        rows = server.book_bridges([book("art-of-war", "strategy", declared=declared), book("deep-work", "productivity")])
        self.assertEqual((rows[0]["kind"], rows[0]["via"], rows[0]["reason"]),
                         ("explicit", ["decision-making"], "Both treat attention as the scarce resource."))

    def test_a_bridge_to_a_missing_book_or_a_broken_entry_is_ignored(self):
        declared = [{"book": "gone", "via": "psychology", "reason": "x"}, "nonsense", {"via": "psychology"}]
        self.assertEqual(server.book_bridges([book("art-of-war", "strategy", declared=declared)]), [])

    def test_a_stronger_overlap_ranks_first(self):
        declared = [{"book": "c", "via": "persuasion", "reason": "Deep shared mechanism in both."}]
        rows = server.book_bridges([book("a", "one", ["psychology"], declared), book("b", "two", ["psychology"]), book("c", "three"),
                                    book("d", "four", ["one"])])
        self.assertEqual([r["kind"] for r in rows], ["explicit", "direct", "shared"])
        self.assertEqual(rows, sorted(rows, key=lambda r: -r["strength"]))

    def test_a_large_library_stays_capped_and_stable(self):
        shelf = [book(f"book-{i:03}", f"cluster-{i % 20}", ["psychology"]) for i in range(100)]
        rows = server.book_bridges(shelf)
        per_book, per_pair = {}, {}
        for r in rows:
            for slug in (r["source"], r["target"]):
                per_book[slug] = per_book.get(slug, 0) + 1
            key = pair(*(f"cluster-{int(s[5:]) % 20}" for s in (r["source"], r["target"])))
            per_pair[key] = per_pair.get(key, 0) + 1
        self.assertLessEqual(max(per_book.values()), server.BRIDGES_PER_BOOK)
        self.assertLessEqual(max(per_pair.values()), server.BRIDGES_PER_CLUSTER_PAIR)
        self.assertEqual(rows, server.book_bridges(list(reversed(shelf))))


def write_book(books: pathlib.Path, slug: str, cluster: str, atomic: int = 20, secondary=()) -> pathlib.Path:
    folder = books / slug
    folder.mkdir(parents=True)
    (folder / "book.json").write_text(json.dumps({"title": slug.title(), "domain": cluster, "cluster": cluster,
                                                  "secondary_clusters": list(secondary)}), encoding="utf-8")
    (folder / "book-index.md").write_text(f"---\ntitle: {slug}\n---\n# {slug}\n[[note-0]]\n", encoding="utf-8")
    (folder / "pillar-one.md").write_text("---\ntype: pillar\n---\n# Pillar One\n[[book-index]]\n", encoding="utf-8")
    for i in range(atomic):
        (folder / f"note-{i}.md").write_text(f"---\ntype: principle\n---\n# Note {i}\n[[pillar-one]]\n", encoding="utf-8")
    return folder


class PayloadAndRegistration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = pathlib.Path(tmp.name).resolve()
        self.books = self.store / "books"

    def register(self, folder: pathlib.Path, cluster: str, links: dict | None = None, *extra: str) -> dict:
        args = [sys.executable, str(SCRIPT), "register", str(folder), "--cluster", cluster, *extra]
        if links is not None:
            path = self.store / "links.json"
            path.write_text(json.dumps(links), encoding="utf-8")
            args += ["--links", str(path)]
        env = {**os.environ, "AGENT_MEMORY_STORE": str(self.store), "PYTHONUTF8": "1"}
        result = subprocess.run(args, env=env, capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def meta(self, slug: str) -> dict:
        return json.loads((self.books / slug / "book.json").read_text(encoding="utf-8"))

    def test_the_library_payload_carries_the_bridges(self):
        write_book(self.books, "art-of-war", "strategy", atomic=2, secondary=["psychology"])
        write_book(self.books, "deep-work", "productivity", atomic=2, secondary=["psychology"])
        with mock.patch.object(server, "store_path", return_value=self.store):
            payload = server.library_response()
        self.assertEqual(pairs(payload["bridges"]), {pair("art-of-war", "deep-work")})
        self.assertEqual(set(payload["bridges"][0]), {"source", "target", "via", "kind", "strength", "reason"})

    def test_a_passing_mention_is_rejected_and_a_core_discipline_is_kept(self):
        folder = write_book(self.books, "art-of-war", "strategy", atomic=40)
        out = self.register(folder, "strategy", {"disciplines": {
            "psychology": [f"note-{i}" for i in range(6)],
            "marketing": ["note-0", "note-1"],
            "economics": ["pillar-one", "book-index", "missing-a", "missing-b", "missing-c"],
        }})
        self.assertEqual(self.meta("art-of-war")["secondary_clusters"], ["psychology"])
        self.assertEqual(sorted(r["discipline"] for r in out["rejected"]), ["economics", "marketing"])

    def test_the_threshold_is_a_tenth_of_the_atomic_notes_and_at_least_three(self):
        small = write_book(self.books, "deep-work", "productivity", atomic=10)
        self.register(small, "productivity", {"disciplines": {"psychology": ["note-0", "note-1", "note-2"], "economics": ["note-0", "note-1"]}})
        self.assertEqual(self.meta("deep-work")["secondary_clusters"], ["psychology"])
        large = write_book(self.books, "art-of-war", "strategy", atomic=60)
        self.register(large, "strategy", {"disciplines": {"psychology": [f"note-{i}" for i in range(5)]}})
        self.assertEqual(self.meta("art-of-war")["secondary_clusters"], [])

    def test_at_most_three_disciplines_the_best_evidenced_first(self):
        folder = write_book(self.books, "art-of-war", "strategy", atomic=20)
        named = {name: [f"note-{i}" for i in range(count)] for name, count in
                 (("psychology", 9), ("economics", 3), ("persuasion", 7), ("security", 5), ("strategy", 12))}
        self.register(folder, "strategy", {"disciplines": named})
        self.assertEqual(self.meta("art-of-war")["secondary_clusters"], ["psychology", "persuasion", "security"])

    def test_the_users_own_secondary_clusters_win(self):
        folder = write_book(self.books, "art-of-war", "strategy")
        self.register(folder, "strategy", {"disciplines": {"psychology": ["note-0", "note-1", "note-2"]}}, "--secondary-clusters", "history")
        self.assertEqual(self.meta("art-of-war")["secondary_clusters"], ["history"])

    def test_a_declared_bridge_needs_two_notes_on_each_side_and_a_real_reason(self):
        write_book(self.books, "deep-work", "productivity")
        write_book(self.books, "clean-code", "engineering")
        folder = write_book(self.books, "art-of-war", "strategy")
        good = {"book": "deep-work", "via": "decision-making", "reason": "Both ration attention before committing to a fight.",
                "notes": ["note-0", "note-1"], "target_notes": ["note-2", "note-3"]}
        weak = [{**good, "book": "clean-code", "target_notes": ["note-2"]}, {**good, "book": "clean-code", "reason": "related"},
                {**good, "book": "art-of-war"}, {**good, "book": "no-such-book"}]
        out = self.register(folder, "strategy", {"bridges": [good, *weak]})
        self.assertEqual([b["book"] for b in self.meta("art-of-war")["bridges"]], ["deep-work"])
        self.assertEqual(len(out["rejected"]), 4)
        self.assertEqual(pairs(out["bridges"]), {pair("art-of-war", "deep-work")})


if __name__ == "__main__":
    unittest.main()
