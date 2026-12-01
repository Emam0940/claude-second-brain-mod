import hashlib
import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock

SERVER = pathlib.Path(__file__).resolve().parents[1] / "server.py"
_spec = importlib.util.spec_from_file_location("lens_server", SERVER)
server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(server)

NOTE = "reference/lens-notes/sam.md"


class CoreNoteDescription(unittest.TestCase):
    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        self.root = pathlib.Path(store.name)
        patchers = [
            mock.patch.object(server, "store_path", return_value=self.root),
            mock.patch.object(server, "changed"),
            mock.patch.object(server, "publish_note_event"),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def abstract_of(self, rel: str) -> str:
        fields, _ = server.parse_frontmatter((self.root / rel).read_text(encoding="utf-8"))
        return fields["abstract"]

    def test_a_new_core_note_takes_its_first_body_sentence_as_description(self):
        result = server.save_note({
            "network": "personal", "title": "Use Make",
            "content": "# Use Make\n\nFor build requests, use the make task. Then more detail.",
        })
        self.assertEqual(self.abstract_of(result["id"]), "For build requests, use the make task.")

    def test_a_bare_slug_abstract_is_replaced_when_an_existing_core_note_is_saved(self):
        path = self.root / NOTE
        path.parent.mkdir(parents=True)
        path.write_text('---\nname: sam\nabstract: "sam"\ntype: reference\n---\n\n# sam\n\nSam is the builder.\n', encoding="utf-8")
        current = hashlib.sha1(path.read_bytes()).hexdigest()
        server.save_note({
            "network": "personal", "id": NOTE, "baseHash": current,
            "content": path.read_text(encoding="utf-8").replace("Sam is the builder.", "Sam is the builder. Works fast."),
        })
        self.assertEqual(self.abstract_of(NOTE), "Sam is the builder.")

    def test_frontmatter_description_wins_over_the_body(self):
        result = server.save_note({
            "network": "personal", "title": "Short",
            "content": '---\nname: short\nabstract: ""\ndescription: "Use this for X."\n---\n\nLong body. More.',
        })
        self.assertEqual(self.abstract_of(result["id"]), "Use this for X.")

    def test_a_hand_written_abstract_is_kept(self):
        result = server.save_note({
            "network": "personal", "title": "Mine",
            "content": '---\nname: mine\nabstract: "My own line"\n---\n\nBody sentence.',
        })
        self.assertEqual(self.abstract_of(result["id"]), "My own line")

    def test_a_long_description_is_clipped_on_a_word_boundary(self):
        body = " ".join(["word"] * 60)
        result = server.save_note({"network": "personal", "title": "Long", "content": f"# Long\n\n{body}"})
        abstract = self.abstract_of(result["id"])
        self.assertLessEqual(len(abstract), server.ABSTRACT_MAX_CHARS)
        self.assertTrue(body.startswith(abstract))
        self.assertFalse(abstract.endswith(" "))


if __name__ == "__main__":
    unittest.main()
