import shutil
import tempfile
import unittest
from pathlib import Path

from notesapp import claude, text as T
from notesapp.pipeline import Pipeline
from notesapp.repo import NoteError, Repo, read, write


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "data").mkdir()
        self.repo = Repo(self.tmp / "notes", self.tmp / "data", trash=lambda p: Path(p).unlink())

    def make(self, rel, content):
        p = self.repo.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        write(p, content)
        return p

    def text(self, rel):
        return read(self.repo.root / rel)


class Text(unittest.TestCase):
    def test_split_round_trips(self):
        for s in ["", "a", "a\n", "a\n\n## Related\n- [[b]]\n", "## Related\n- x", "a\n```\n## Related\n```\n",
                  "a\n## Related\nx\n## Later\ny\n", "a\n\n\n## Related\n"]:
            self.assertEqual("".join(T.split_related(s)), s)
        self.assertEqual(T.split_related("a\n## Related\nx\n## Later\n")[2], "")
        self.assertEqual(T.split_related("a\n```\n## Related\n```\n")[2], "")

    def test_join_leaves_one_blank_line(self):
        for body in ("a", "a\n", "a\n\n"):
            self.assertEqual(T.join_related(body, "", "## Related\n"), "a\n\n## Related\n")

    def test_hash_ignores_related_and_crlf(self):
        self.assertEqual(T.content_hash("a\nb\n"), T.content_hash("a\r\nb\r\n\r\n## Related\r\n- x\r\n"))

    def test_tags(self):
        self.assertEqual(T.tags_of("#Project #measurements\n# Title\ntext #no\n"), ["project", "measurements"])
        self.assertEqual(T.tags_of("# Title\n\n#a, #b/c\n\nbody\n#late"), ["a", "b/c"])
        self.assertEqual(T.tags_of("text\n#late"), [])
        self.assertEqual(T.tags_of("## Heading\n#late"), [])
        self.assertEqual(T.tags_of("#123\n"), [])

    def test_resolve(self):
        rels = ["a.md", "sub/b.md", "sub/c.txt", "deep/er/a.md"]
        self.assertEqual(T.resolve("a", rels), "a.md")
        self.assertEqual(T.resolve("sub/b", rels), "sub/b.md")
        self.assertEqual(T.resolve("c", rels), "sub/c.txt")
        self.assertEqual(T.resolve("../a.md", rels, "sub/b.md"), "a.md")
        self.assertIsNone(T.resolve("zzz", rels))

    def test_names_and_keys(self):
        self.assertEqual(T.safe_filename('../../etc: "x"?'), "etc x")
        self.assertEqual(T.jira_keys("see ABC-12, UTF-8 and ABC-12"), ["ABC-12"])
        self.assertEqual(T.kind_of("meetings/x.md"), "Meeting")
        self.assertEqual(T.title_of("x.md", "text\n# Real Title\n"), "Real Title")


class Repository(Base):
    def test_untouched_save_writes_nothing_and_keeps_crlf(self):
        for i, s in enumerate(["a\n\n## Related\n- [[b]]\n", "a\r\nb\r\n\r\n## Related\r\n- c\r\n", "x\n\n\n", ""]):
            p = self.make(f"{i}.md", s)
            n = self.repo.load(f"{i}.md")
            out = self.repo.save(n["rel"], n["body"], n["sep"], n["related"], n["body"], n["related"], n["crlf"])
            self.assertFalse(out["written"])
            self.assertEqual(read(p), s)

    def test_stale_editor_keeps_newer_related_and_backs_up_conflicts(self):
        self.make("n.md", "one\n")
        n = self.repo.load("n.md")
        self.make("n.md", "one\n\n## Related\n- [[x]]\n")
        out = self.repo.save("n.md", "two\n", "", "", n["body"], n["related"])
        self.assertIsNone(out["conflict"])
        self.assertEqual(self.text("n.md"), "two\n\n## Related\n- [[x]]\n")
        self.make("n.md", "other\n")
        out = self.repo.save("n.md", "mine\n", "", "", "two", "")
        self.assertEqual(read(out["conflict"]), "other\n")

    def test_typed_blank_lines_survive_autosave(self):
        self.make("n.md", "a\n\n## Related\n- x\n")
        n = self.repo.load("n.md")
        out = self.repo.save("n.md", "a\n", n["sep"], n["related"], n["body"], n["related"])
        self.assertEqual(out["body"], "a\n")
        out = self.repo.save("n.md", "a\nb", out["sep"], out["related"], out["body"], out["related"])
        self.assertIsNone(out["conflict"])
        self.assertEqual(self.text("n.md"), "a\nb\n\n## Related\n- x\n")

    def test_search_and_sort(self):
        self.make("apple pie.md", "crust crust")
        self.make("b.md", "crust\n\n## Related\n- apple\n")
        self.assertEqual([r["rel"] for r in self.repo.list("pie apple")], ["apple pie.md"])
        self.assertEqual([r["rel"] for r in self.repo.list("crust")], ["apple pie.md", "b.md"])
        self.assertEqual([r["rel"] for r in self.repo.list("apple")], ["apple pie.md"])  # not via Related
        self.repo.db.bump("b.md", "opened")
        self.assertEqual(self.repo.list(sort="opened")[0]["rel"], "b.md")

    def test_tags_in_database(self):
        self.make("a.md", "# A\n")
        self.repo.db.set_tags("a.md", ["Big-Plan"])
        self.assertEqual(self.repo.tags(), {"big-plan": 1})
        self.assertEqual([r["rel"] for r in self.repo.list(only=["big-plan"])], ["a.md"])
        self.repo.rename("a.md", "b")
        self.assertEqual(self.repo.db.tags("b.md"), ["Big-Plan"])
        self.assertEqual((self.repo.root / "b.md").read_text(), "# A\n")

    def test_tag_filter(self):
        self.make("a.md", "#x #y\n")
        self.make("b.md", "#x\n")
        self.make("c.md", "none\n")
        rels = lambda **kw: sorted(r["rel"] for r in self.repo.list(**kw))
        self.assertEqual(rels(only=["x"]), ["a.md", "b.md"])
        self.assertEqual(rels(only=["x", "y"]), ["a.md"])
        self.assertEqual(rels(hide=["y"]), ["b.md", "c.md"])
        self.assertEqual(self.repo.tags(), {"x": 2, "y": 1})

    def test_search_groups(self):
        self.make("body.md", "about c++ and Robots\n")
        self.make("tag.md", "#robots\ntext c++\n")
        self.make("robots.md", "#robots\nrobots\n")
        got = lambda q: [(r["group"], r["rel"]) for r in self.repo.list(q)]
        self.assertEqual(got("robots"), [("title", "robots.md"), ("tags", "tag.md"), ("body", "body.md")])
        self.assertEqual(got("#robots")[0][0], "tags")
        self.assertEqual(got("c++ tag"), [("body", "tag.md")])  # regex characters are literal
        self.assertEqual({g for g, _ in got("")}, {""})

    def test_rename_rewrites_links_and_keeps_counts(self):
        self.make("sub/old.md", "me [[old#top]]")
        self.make("n.md", "[[old|lbl]] [[sub/old.md]] `[[old]]` [[older]]")
        self.repo.db.bump("sub/old.md", "opened")
        self.assertEqual(self.repo.rename("sub/old.md", "new"), "sub/new.md")
        self.assertEqual(self.text("n.md"), "[[new|lbl]] [[sub/new.md]] `[[old]]` [[older]]")
        self.assertEqual(self.text("sub/new.md"), "me [[new#top]]")
        self.assertEqual(self.repo.db.get("sub/new.md")["opened"], 1)
        self.make("taken.md", "")
        with self.assertRaises(NoteError):
            self.repo.rename("n.md", "taken")

    def test_import_refreshes_and_keeps_related(self):
        src = self.tmp / "plan.md"
        src.write_text("v1\n")
        rel = self.repo.import_file(str(src))
        self.assertEqual(rel, "plan.md")
        self.assertEqual(self.repo.db.tags(rel), ["claude"])
        self.make(rel, "v1\n\n## Related\n- [[x]]\n")
        self.repo.rename(rel, "renamed")
        src.write_text("v2\n")
        self.assertEqual(self.repo.import_file(str(src)), "renamed.md")
        self.assertEqual(self.text("renamed.md"), "v2\n\n## Related\n- [[x]]\n")
        self.make("renamed.md", "my edit\n")
        self.assertEqual(self.repo.import_file(str(src)), "renamed.md")
        self.assertEqual(self.text("renamed.md"), "my edit\n")
        src.write_text("v3\n")
        self.assertEqual(self.repo.import_file(str(src)), "plan.md")
        self.assertEqual((self.text("renamed.md"), self.text("plan.md")), ("my edit\n", "v3\n"))
        with self.assertRaises(NoteError):
            self.repo.import_file("/etc/hostname")


class Linking(Base):
    def setUp(self):
        super().setUp()
        self.calls, self.fail, self.picks = [], False, [{"path": "b.md", "reason": "same topic"}]
        self.pipe = Pipeline(self.repo, ask=self.fake)
        self.make("a.md", "about filament ABC-7\n")
        self.make("b.md", "filament stock\n")
        self.make("c.md", "unrelated\n")

    def fake(self, system, prompt, schema, cwd):
        self.calls.append(prompt)
        if self.fail:
            raise claude.Unavailable("limit reached")
        return {"title": "Filament: order?"} if "title" in schema["properties"] else {"links": self.picks}

    def test_ai_off_keeps_jobs_waiting(self):
        on = False
        self.pipe.enabled = lambda: on
        self.pipe.note_closed("a.md")
        self.pipe.drain()
        self.assertEqual((self.calls, self.queued()), ([], 1))
        on = True
        self.pipe.drain()
        self.assertEqual((len(self.calls), self.queued()), (1, 0))

    def queued(self):
        return len(self.repo.db.q("SELECT * FROM queue"))

    def test_links_and_keeps_hand_written_lines(self):
        self.make("a.md", "about filament ABC-7\n\n## Related\n- my own line\n")
        self.pipe.note_closed("a.md")
        self.pipe.drain()
        self.assertEqual(self.text("a.md"),
                         "about filament ABC-7\n\n## Related\n- my own line\n- [[b]] — same topic\n- ABC-7\n")
        self.picks = [{"path": "c.md", "reason": "new"}, {"path": "../evil", "reason": "x"}]
        self.pipe.note_closed("a.md")
        self.assertEqual(self.queued(), 0)  # body unchanged
        self.repo.db.enqueue("a.md", "link", force=True)
        self.pipe.drain()
        self.assertEqual(self.text("a.md"), "about filament ABC-7\n\n## Related\n- my own line\n- [[c]] — new\n- ABC-7\n")

    def test_unavailable_keeps_the_job_for_later(self):
        self.fail = True
        self.pipe.note_closed("a.md")
        self.pipe.drain()
        self.assertEqual(self.queued(), 1)
        self.assertEqual(self.text("a.md"), "about filament ABC-7\n")
        self.fail = False
        Pipeline(self.repo, ask=self.fake).drain()  # "next time the app opens"
        self.assertEqual(self.queued(), 0)
        self.assertIn("[[b]]", self.text("a.md"))

    def test_no_results_leaves_file_alone(self):
        self.picks = []
        self.make("c.md", "unrelated\n")
        self.pipe.note_closed("c.md")
        self.pipe.drain()
        self.assertEqual(self.text("c.md"), "unrelated\n")

    def test_link_off_note_is_not_sent_as_a_candidate(self):
        self.repo.db.set("c.md", link_off=1)
        self.pipe.note_closed("a.md")
        self.pipe.drain()
        self.assertNotIn("unrelated", self.calls[0])

    def test_link_off(self):
        self.repo.db.set("a.md", link_off=1)
        self.pipe.note_closed("a.md")
        self.pipe.drain()
        self.assertEqual((self.queued(), self.calls), (0, []))

    def test_capture_is_named_then_linked(self):
        rel = self.repo.capture()
        self.make(rel, "order more filament\n")
        self.pipe.note_closed(rel)
        self.pipe.drain()
        self.assertTrue(self.text("Filament order.md").startswith("# Filament: order?\n\norder more filament\n"))
        self.assertIn("[[b]]", self.text("Filament order.md"))
        self.assertFalse((self.repo.root / rel).exists())
        self.assertEqual(self.queued(), 0)

    def test_own_title_names_the_file_without_claude(self):
        rel = self.repo.capture()
        self.make(rel, "# My title\n#mine\n\nfilament\n")
        self.fail = True  # no tokens: naming still works
        self.pipe.note_closed(rel)
        self.pipe.drain()
        self.assertEqual(self.text("My title.md"), "# My title\n#mine\n\nfilament\n")
        self.assertEqual([r["relpath"] for r in self.repo.db.q("SELECT relpath FROM queue")], ["My title.md"])

    def test_claude_title_keeps_tags(self):
        rel = self.repo.capture()
        self.make(rel, "#mine\n\nfilament\n")
        self.repo.db.set(rel, link_off=1)
        self.pipe.note_closed(rel)
        self.pipe.drain()
        self.assertEqual(self.text("Filament order.md"), "# Filament: order?\n#mine\n\nfilament\n")

    def test_empty_capture_is_removed(self):
        rel = self.repo.capture()
        self.assertTrue(self.repo.discard_if_empty_capture(rel))
        self.assertFalse((self.repo.root / rel).exists())


if __name__ == "__main__":
    unittest.main()
