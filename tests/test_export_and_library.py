"""Memo export (.md, .docx), chat rename and delete, and search over saved memos.

No model and no network. Run: .venv/bin/python -m unittest tests.test_export_and_library
"""
from __future__ import annotations

import http.client
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import quote
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "harness"))
sys.path.insert(0, str(ROOT / "tests"))

import chat  # noqa: E402
import export_memo as ex  # noqa: E402
import matters  # noqa: E402
import search_runs as sr  # noqa: E402
import server  # noqa: E402
from isolation import isolate  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NAME = "Draft_<v2>_*final*.pdf"
ESCAPED = r"Draft\_\<v2\>\_\*final\*.pdf"
CITE = f"[{ESCAPED}, line 4](#src=D1%3A2&lines=4-4)"
LONG = "Compare <v2> with *x* | y\n# not a heading\nlast line"
MEMO = f"""# Research memo — Librar Dispute

## Governing Provisions

### Exit payment

| # | Provision | Effect |
|---|---|---|
| 1 | [**Offer \\| terms**](#provision=1) `signed` | Pays & ends |
| 2 | [**Release**](#provision=2) | Bars \\<claims\\> |

#### 1. Offer terms `never signed`

> (a) First words—“quoted” § 5
>
> (b) Second words

{CITE}

#### 2. Release

*Exact wording not found here. Open the section to check it.*

1. **Outer item** text

   Indented paragraph

   > Quoted in the item

   1. Nested item

      > Quoted deeper

- a bullet with `a\\*b` code and *italic words*
"""
FOLLOWUPS = [
    {"n": 1, "message": "s 1707B", "section_md": "## Follow-up 1: s 1707B\n\nShort answer.\n"},
    {"n": 2, "message": LONG,
     "section_md": f"## Follow-up 2: {LONG.splitlines()[0]}\n\nLong answer, {CITE}.\n"},
]


def item(**over) -> dict:
    return {"run": "20261226T061315Z-chat", "model": "qwen3.5_4b", "id": "live-1", "kind": "chat",
            "question": "Is <v2> due?\n# really", "doc": "far", "doc_title": "Librar *Dispute*",
            "created": "2026-12-26T06:13:15+00:00", "memo": MEMO, "followups": FOLLOWUPS,
            "units": {"units": 42, "sections": 12}, "build": {"seconds": 74.2}, "sent_total": 0, **over}


def matter_item(**egress) -> dict:
    return item(doc="matter:m-0123456789ab",
                egress={"kind": "matter", "outbound_chars": None, "mapped_at": None, **egress})


class Helpers(unittest.TestCase):
    def test_plain_links(self):
        self.assertEqual(ex.plain_links(CITE), f"{NAME}, line 4")
        self.assertEqual(ex.plain_links(CITE, keep_escapes=True), f"{ESCAPED}, line 4")
        cell = r"| [**Rent \[2020\] \| x**](#provision=1) |"
        self.assertEqual(ex.plain_links(cell), r"| **Rent [2020] \| x** |")
        self.assertEqual(ex.plain_links(cell, keep_escapes=True), r"| **Rent \[2020\] \| x** |")
        self.assertEqual(ex.plain_links("[site](https://example.com) [D1:2]"), "[site](https://example.com) [D1:2]")

    def test_export_filename(self):
        run = "20261226T061315Z-chat"
        self.assertEqual(ex.export_filename("Sustainability reporting", run, "docx"),
                         "localmemo-sustainability-reporting-2026-12-26.docx")
        self.assertEqual(ex.export_filename("Résumé: “§ 206.5”?", "x", "md"), "localmemo-resume-206-5.md")
        self.assertEqual(ex.export_filename("", run, "md"), "localmemo-research-memo-2026-12-26.md")
        self.assertEqual(ex.export_filename("../../etc/passwd", "x", "md"), "localmemo-etc-passwd.md")
        self.assertEqual(ex.export_filename("a" * 55 + " bcd", "x", "md"), f"localmemo-{'a' * 55}.md")

    def test_sections(self):
        self.assertEqual(ex.strip_leading_h1("# Research memo — Act\n\n\n## Next\n"), "## Next\n")
        self.assertEqual(ex.strip_leading_h1("## Next\n\n# Later\n"), "## Next\n\n# Later\n")
        self.assertEqual(ex.split_followup_section("## Follow-up 1: q\n\nbody\n"), ("Follow-up 1: q", "body\n"))
        self.assertEqual(ex.split_followup_section("body"), ("", "body"))
        self.assertIsNone(ex.followup_extra_question({"message": "x" * 120}))
        self.assertEqual(ex.followup_extra_question({"message": "x" * 121}), "x" * 121)
        self.assertEqual(ex.followup_extra_question({"message": LONG}), LONG)


class Footer(unittest.TestCase):
    def test_note_and_summary(self):
        f = ex.build_footer(item())
        self.assertIn("Block-quoted passages are the source's own words.", f["verification_note"])
        self.assertNotIn("word-for-word", f["verification_note"])
        self.assertNotIn("No local-model", f["verification_note"])
        self.assertEqual(f["source_summary"],
                         "Compiled locally with qwen3.5:4b (42 passages across 12 sections, 1m 14s).")
        self.assertEqual(ex.build_footer(item(units={}, build={}))["source_summary"],
                         "Compiled locally with qwen3.5:4b.")

    def test_privacy_records(self):
        record = lambda it: ex.build_footer(it)["privacy_record"]  # noqa: E731
        self.assertEqual(record(item()), "0 characters sent — nothing left this computer.")
        # Files can be sent as written and a matter mapped again: never "redacted", never "once".
        mapped = record(matter_item(outbound_chars=3790284, mapped_at="2026-12-24T03:38:31Z"))
        self.assertTrue(mapped.endswith("; most recent recorded mapping: 3,790,284 characters, 2026-12-24."), mapped)
        self.assertNotIn("redacted", mapped)
        self.assertNotIn("once", mapped)
        self.assertTrue(record(matter_item(outbound_chars=5)).endswith("mapping: 5 characters."))
        self.assertTrue(record(matter_item(mapped_at="2026-12-24T03:38:31Z")).endswith("mapping: 2026-12-24."))
        self.assertTrue(record(matter_item()).endswith("for mapping after approval in LocalMemo."))
        self.assertEqual(record(item(kind="evaluation", sent_total=1234)),
                         "Recorded evaluation run (1,234 characters sent to evaluation readers).")


class Markdown(unittest.TestCase):
    def test_document(self):
        md = ex.render_markdown(item())
        self.assertTrue(md.startswith("# Legal Research Memo\n"))
        self.assertNotIn("# Research memo — Librar", md)
        self.assertNotIn("#src=", md)
        self.assertNotIn("#provision=", md)
        self.assertEqual(md.count("s 1707B"), 1)
        self.assertIn(f"{ESCAPED}, line 4", md)
        self.assertIn("Exact wording not found here.", md)
        self.assertIn(r"Librar \*Dispute\*", md)
        self.assertIn("Compare \\<v2\\> with \\*x\\* \\| y  \n\\# not a heading  \nlast line", md)
        self.assertIn("Is \\<v2\\> due?  \n\\# really", md)
        self.assertNotIn("<v2>", md)
        self.assertNotIn("\n# not a heading", md)

    def test_title_is_plain_text(self):
        self.assertTrue(ex.render_markdown(item(title="*Bold* <b>")).startswith("# \\*Bold\\* \\<b\\>\n"))

    def test_privacy_is_opt_in(self):
        footer = ex.build_footer(item())
        md, full = ex.render_markdown(item()), ex.render_markdown(item(), include_privacy=True)
        for text in (md, full):
            self.assertIn(footer["verification_note"], text)
        self.assertNotIn(footer["privacy_record"], md)
        self.assertIn(footer["privacy_record"], full)


class Docx(unittest.TestCase):
    def setUp(self):
        self.zip = zipfile.ZipFile(io.BytesIO(ex.render_docx(item())))
        self.root = ElementTree.fromstring(self.zip.read("word/document.xml"))
        self.paragraphs = list(self.root.iter(f"{W}p"))

    @staticmethod
    def text(node) -> str:
        return "".join({f"{W}t": n.text or "", f"{W}br": "\n", f"{W}tab": "\t"}.get(n.tag, "") for n in node.iter())

    def find(self, part: str):
        found = [p for p in self.paragraphs if part in self.text(p)]
        self.assertTrue(found, part)
        return found[0]

    def style(self, p) -> str | None:
        s = p.find(f"{W}pPr/{W}pStyle")
        return None if s is None else s.get(f"{W}val")

    def left(self, p) -> int:
        ind = p.find(f"{W}pPr/{W}ind")
        return 0 if ind is None else int(ind.get(f"{W}left"))

    def run_of(self, p, part: str):
        return next(r for r in p.iter(f"{W}r") if part in self.text(r))

    def test_package(self):
        names = set(self.zip.namelist())
        for name in names:
            ElementTree.fromstring(self.zip.read(name))
        for rels, base in (("_rels/.rels", ""), ("word/_rels/document.xml.rels", "word/")):
            for r in ElementTree.fromstring(self.zip.read(rels)):
                self.assertIn(base + r.get("Target"), names)
        for part in ElementTree.fromstring(self.zip.read("[Content_Types].xml")):
            if part.get("PartName"):
                self.assertIn(part.get("PartName").lstrip("/"), names)

    def test_styles_used_exist(self):
        styles = {s.get(f"{W}styleId") for s in ElementTree.fromstring(self.zip.read("word/styles.xml"))}
        self.assertLessEqual({self.style(p) for p in self.paragraphs} - {None}, styles)

    def test_blocks(self):
        for p in self.paragraphs:
            self.assertFalse(self.text(p).lstrip().startswith(">"), self.text(p))
        self.assertEqual(self.style(self.find("(a) First words—“quoted” § 5")), "Quote")
        self.assertEqual(self.style(self.find("(b) Second words")), "Quote")
        heading = self.find("1. Offer terms")
        self.assertEqual((self.style(heading), self.text(heading)), ("Heading4", "1. Offer terms never signed"))
        self.assertNotIn("Research memo — Librar", self.text(self.root))
        self.assertNotIn("#src=", self.text(self.root))

    def test_nesting(self):
        outer, para, quoted, nested, deeper = (self.left(self.find(t)) for t in (
            "Outer item", "Indented paragraph", "Quoted in the item", "Nested item", "Quoted deeper"))
        self.assertEqual(outer, para)
        self.assertGreater(quoted, para)
        self.assertGreater(nested, outer)
        self.assertGreater(deeper, quoted)
        self.assertEqual(self.text(self.find("Outer item")), "1.\tOuter item text")
        self.assertEqual(self.style(self.find("Quoted deeper")), "Quote")

    def test_table(self):
        rows = [[self.text(c) for c in r.iter(f"{W}tc")] for r in self.root.iter(f"{W}tr")]
        self.assertEqual(rows, [["#", "Provision", "Effect"], ["1", "Offer | terms signed", "Pays & ends"],
                                ["2", "Release", "Bars <claims>"]])
        first = next(self.root.iter(f"{W}tr"))
        self.assertIsNotNone(first.find(f"{W}trPr/{W}tblHeader"))

    def test_inline(self):
        cite = self.find(NAME)
        self.assertEqual(self.text(cite), f"{NAME}, line 4")
        self.assertIsNone(cite.find(f".//{W}i"))
        bullet = self.find("a bullet with")
        self.assertEqual(self.text(bullet), "•\ta bullet with a\\*b code and italic words")
        self.assertIsNotNone(self.run_of(bullet, "a\\*b").find(f"{W}rPr/{W}rFonts"))
        self.assertIsNotNone(self.run_of(bullet, "italic words").find(f"{W}rPr/{W}i"))

    def test_emphasis_inside_emphasis(self):
        def runs(md):
            body = ElementTree.fromstring(f'<x xmlns:w="{W[1:-1]}">{ex._inline(md)}</x>')
            return [(self.text(r), r.find(f".//{W}b") is not None, r.find(f".//{W}i") is not None)
                    for r in body.iter(f"{W}r")]
        self.assertEqual(runs("**a *b***"), [("a ", True, False), ("b", True, True)])
        self.assertEqual(runs("*a **b***"), [("a ", False, True), ("b", True, True)])
        self.assertEqual(runs("***x***"), [("x", True, True)])
        self.assertEqual(runs("2 * 3 ** 4 ` 5"), [("2 * 3 ** 4 ` 5", False, False)])
        self.assertEqual(runs("a \x01b"), [("a b", False, False)])

    def test_typed_text_is_literal(self):
        p = self.find("# not a heading")
        self.assertEqual(self.text(p), LONG)
        self.assertIsNone(self.style(p))
        self.assertIsNone(p.find(f".//{W}i"))
        self.assertEqual(self.text(self.find("# really")), "Is <v2> due?\n# really")
        self.assertEqual(sum("s 1707B" in self.text(p) for p in self.paragraphs), 1)

    def test_privacy_is_opt_in(self):
        record = ex.build_footer(item())["privacy_record"]
        self.assertNotIn(record, self.text(self.root))
        self.assertIn(ex.VERIFICATION_NOTE, self.text(self.root))
        full = zipfile.ZipFile(io.BytesIO(ex.render_docx(item(), include_privacy=True)))
        self.assertIn(record, self.text(ElementTree.fromstring(full.read("word/document.xml"))))


# ------------------------------------------------------------------ search

SRC_LABOR = "[Labor Code, Section 206.5, lines 12–18](#src=D3%3A%C2%A7206.5&lines=12-18&cols=0-94)"
SRC_CORP = "[Corporations Act, s 1707B, line 40](#src=s%201707B&lines=40-40)"


class Citations(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(sr.normalize_citation("D3 : §206.5"), "d3:206.5")
        self.assertEqual(sr.normalize_citation("ss 1707B"), "s 1707b")
        for q, key, want in (("d3:206.5", "d3:206.5", "exact"), ("206.5", "d3:206.5", "exact"),
                             ("schedule 2", "d1:schedule 2", "exact"), ("206", "d3:206.5", "partial"),
                             ("06.5", "d3:206.5", None), ("30", "s 305", None), ("30", "130", None),
                             ("30", "s 30", "partial"), ("s", "s 30", None)):
            with self.subTest(q=q, key=key):
                self.assertEqual(sr.match_citation_key(key, q), want)

    def test_extract(self):
        body, cites = sr.extract_searchable(
            f"## Head\n\n> (a) One.\n>\n> (b) **Two** \\*x\\*\n\n| A | B |\n|---|---|\n| [**C \\| D**](#provision=1) | e |\n\n- {SRC_LABOR}\n")
        self.assertEqual(body, "Head (a) One. (b) Two *x* A B C | D e Labor Code, Section 206.5, lines 12–18")
        (key, norm, start, end), = cites
        self.assertEqual((key, norm), ("D3:§206.5", "d3:206.5"))
        self.assertEqual(body[start:end], "Labor Code, Section 206.5, lines 12–18")

    def test_fold_maps_back(self):
        text = "Straße “x”–y"
        folded, index = sr.fold_with_map(text)
        self.assertEqual(folded, 'strasse "x"-y')
        self.assertEqual(text[index[folded.index('"')]], "“")


# ------------------------------------------------------------------ HTTP

class Http(unittest.TestCase):
    """A temporary runs and matters folder behind the real server."""

    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        isolate(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.runs = self.tmp / "runs"
        self.runs.mkdir()
        for p in (mock.patch.object(server, "RUNS", self.runs),
                  mock.patch.object(matters, "MATTERS_DIR", self.tmp / "matters"),
                  mock.patch.object(server, "_doc_field", lambda doc, field, scope="workspace":
                                    "Federal Acquisition Regulation" if field == "title" else 1000)):
            p.start()
            self.addCleanup(p.stop)
        server._chat_active.clear()
        self.addCleanup(server._chat_active.clear)

    def chat(self, n=1, question="Is it due?", memo="# Research memo — FAR\n\nText.\n", doc="far", **extra) -> str:
        """A saved chat; returns its path under /api/item/ and /api/chat/."""
        run = f"202612{n:02d}T000000Z-chat"
        folder = self.runs / run / "fake_1b" / f"live-{n}"
        folder.mkdir(parents=True)
        (folder / "question.json").write_text(json.dumps(
            {"id": f"live-{n}", "doc": doc, "question": question, "model": "fake:1b",
             "created": f"2026-12-{n:02d}T00:00:00+00:00", "set": "live", **extra}))
        (folder / "memo.md").write_text(memo, encoding="utf-8")
        chat.save_state(folder, {"version": chat.STATE_VERSION, "doc": doc, "question": question, "listing": False,
                                 "memo_chars": len(memo), "forms": [], "open_pointers": [],
                                 "sections": [{"n": 0, "kind": "memo", "build": {"seconds": 5}, "nodes": []}]})
        return f"{run}/fake_1b/live-{n}"

    def evaluation(self) -> str:
        path = "20261214T000000Z-memo-dialogue/fake_1b/live-old"
        folder = self.runs / path
        folder.mkdir(parents=True)
        (folder / "question.json").write_text(json.dumps({"id": "live-old", "doc": "far", "question": "Old?"}))
        (folder / "memo.md").write_text("# Research memo — FAR\n\nOld memo.\n", encoding="utf-8")
        (folder / "sonnet.md").write_text("ANSWER yes")
        (folder / "state.json").write_text("{}")
        return path

    def raw(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        data = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, body=data, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
        r = conn.getresponse()
        out = r.status, dict(r.getheaders()), r.read()
        conn.close()
        return out

    def req(self, method, path, body=None, headers=None):
        status, _, raw = self.raw(method, path, body, headers)
        return status, json.loads(raw)

    def listed(self) -> dict:
        return {f"{it['run']}/{it['model']}/{it['id']}": it
                for r in self.req("GET", "/api/runs")[1] for it in r["items"]}

    def search(self, q) -> list[dict]:
        status, data = self.req("GET", f"/api/search?q={quote(q, safe='')}")
        self.assertEqual(status, 200, data)
        return data["results"]


class RenameDelete(Http):
    def test_rename(self):
        path = self.chat()
        self.assertNotIn("title", self.listed()[path])
        status, data = self.req("PATCH", f"/api/chat/{path}", {"title": "  Phase-in \n Group 2 "})
        self.assertEqual((status, data["title"]), (200, "Phase-in Group 2"))
        self.assertEqual(self.listed()[path]["title"], "Phase-in Group 2")
        self.assertEqual(self.req("GET", f"/api/item/{path}")[1]["title"], "Phase-in Group 2")
        self.assertEqual(self.req("PATCH", f"/api/chat/{path}", {"title": ""})[1]["title"], None)
        self.assertNotIn("title", self.listed()[path])
        self.assertEqual(sorted(p.name for p in (self.runs / path).iterdir()),
                         ["memo.md", "question.json", "state.json"])

    def test_rename_refusals(self):
        path, old = self.chat(), self.evaluation()
        for target, body, headers, want in (
                (path, {"title": "x" * 161}, None, 400), (path, {"title": "x", "doc": "y"}, None, 400),
                (path, {"title": 3}, None, 400), (path, {}, None, 400), (old, {"title": "x"}, None, 403),
                ("20261299T000000Z-chat/fake_1b/nope", {"title": "x"}, None, 404),
                (path, {"title": "x"}, {"Origin": "https://evil.example"}, 403)):
            with self.subTest(target=target, body=body):
                self.assertEqual(self.req("PATCH", f"/api/chat/{target}", body, headers)[0], want)
        self.assertEqual(self.req("PATCH", f"/api/chat/{path}", {"title": "x" * 160})[0], 200)

    def test_delete(self):
        path, old = self.chat(), self.evaluation()
        self.assertEqual(self.req("DELETE", f"/api/chat/{old}")[0], 403)
        self.assertEqual(self.req("DELETE", f"/api/chat/{path}", headers={"Origin": "https://evil.example"})[0], 403)
        server._chat_active[str((self.runs / path).resolve())] = "job"
        status, data = self.req("DELETE", f"/api/chat/{path}")
        self.assertEqual((status, data["error"]), (409, "Cannot delete a chat while a follow-up is running."))
        server._chat_active.clear()
        run, model, qid = path.split("/")
        self.assertEqual(self.req("DELETE", f"/api/chat/{path}"),
                         (200, {"deleted": {"run": run, "model": model, "id": qid}}))
        self.assertEqual([p.name for p in self.runs.iterdir()], [old.split("/")[0]])
        self.assertNotIn(path, self.listed())
        self.assertEqual(self.req("GET", f"/api/item/{path}")[0], 404)
        self.assertEqual(self.req("DELETE", f"/api/chat/{path}")[0], 404)

    def test_files_that_cannot_be_deleted_are_retried(self):
        path = self.chat()
        with mock.patch.object(chat.shutil, "rmtree", side_effect=OSError("busy")):
            status, data = self.req("DELETE", f"/api/chat/{path}")
            self.assertEqual(chat.cleanup_deleting(self.runs), 0)
        self.assertEqual((status, data["removedFromList"]), (500, True))
        self.assertIn("removed from your list", data["error"])
        self.assertNotIn(path, self.listed())
        self.assertEqual(self.req("GET", f"/api/item/{path}")[0], 404)
        self.assertEqual(len(list(self.runs.glob(".deleting-*"))), 1)
        self.assertEqual(chat.cleanup_deleting(self.runs), 1)
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_follow_up_after_a_delete_is_404(self):
        path = self.chat()
        folder = self.runs / path

        def deleted_meanwhile(folder_):
            shutil.rmtree(folder)
            return {"doc": "far", "model": "fake:1b"}

        jobs = set(server._jobs)
        with mock.patch.object(server, "_live_question", deleted_meanwhile):
            with self.assertRaises(server.ChatError) as e:
                server.start_followup(*path.split("/"), "52.204-25")
        self.assertEqual(e.exception.status, 404)
        self.assertEqual((set(server._jobs), server._chat_active), (jobs, {}))

    def test_paths_outside_runs(self):
        self.chat()
        with mock.patch.object(server, "demo_available", lambda: True):
            for dots in ("..", "%2e%2e"):
                for method, path in (("GET", f"/api/item/{dots}/x/y"), ("GET", f"/api/item/x/{dots}/{dots}"),
                                     ("GET", f"/api/item/{dots}/x/y/export?format=md"),
                                     ("GET", f"/api/demo/item/{dots}/x/y"), ("PATCH", f"/api/chat/{dots}/x/y"),
                                     ("DELETE", f"/api/chat/{dots}/x/y"), ("DELETE", f"/api/chat/x-chat/{dots}/{dots}")):
                    with self.subTest(method=method, path=path):
                        status, data = self.req(method, path, {"title": "x"} if method == "PATCH" else None)
                        self.assertIn(status, (400, 404))
                        self.assertIn("error", data)


class Export(Http):
    def test_formats(self):
        docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        for path in (self.chat(title="Phase-in"), self.evaluation()):
            for fmt, ctype in (("docx", docx), ("md", "text/markdown; charset=utf-8")):
                with self.subTest(path=path, fmt=fmt):
                    status, headers, body = self.raw("GET", f"/api/item/{path}/export?format={fmt}")
                    self.assertEqual((status, headers["Content-Type"]), (200, ctype))
                    self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                    self.assertEqual(headers["Cache-Control"], "no-store")
                    self.assertTrue(headers["Content-Disposition"].startswith('attachment; filename="localmemo-'))
                    self.assertIn("filename*=UTF-8''localmemo-", headers["Content-Disposition"])
                    self.assertTrue(body.startswith(b"PK" if fmt == "docx" else b"# "))

    def test_privacy_parameter(self):
        path = f"/api/item/{self.chat()}"
        footer = self.req("GET", path)[1]["export_footer"]
        plain = self.raw("GET", f"{path}/export?format=md")[2].decode()
        full = self.raw("GET", f"{path}/export?format=md&privacy=1")[2].decode()
        self.assertIn(footer["verification_note"], plain)
        self.assertNotIn(footer["privacy_record"], plain)
        self.assertIn(footer["privacy_record"], full)

    def test_refusals(self):
        path = f"/api/item/{self.chat()}/export"
        for query in ("format=md&privacy=0", "format=md&privacy=true", "format=md&privacy=",
                      "format=md&privacy=1&privacy=1", "format=pdf", "format=", "", "format=md&format=docx"):
            with self.subTest(query=query):
                self.assertEqual(self.req("GET", f"{path}?{query}")[0], 400)
        self.assertEqual(self.req("GET", "/api/item/x-chat/fake_1b/nope/export?format=md")[0], 404)
        self.assertEqual(self.req("GET", path.replace("/api/item", "/api/demo/item") + "?format=md")[0], 404)
        self.assertEqual(self.req("GET", f"{path}?format=md", headers={"Origin": "https://evil.example"})[0], 403)


class Search(Http):
    def ids(self, q) -> list[str]:
        return [h["id"] for h in self.search(q)]

    def test_citations(self):
        self.chat(1, memo=f"# M\n\nWages must be paid first. {SRC_LABOR} says so.\n")
        self.chat(2, memo=f"# M\n\nThe transition rule. {SRC_CORP}\n")
        for q in ("D3:§206.5", "D3:206.5", "206.5"):
            with self.subTest(q=q):
                hit, = self.search(q)
                self.assertEqual((hit["id"], hit["match_in"], hit["kind"]), ("live-1", "citation", "chat"))
                self.assertEqual(hit["snippet"]["match"], "Labor Code, Section 206.5, lines 12–18")
                self.assertIn("Wages must be paid first.", hit["snippet"]["before"])
                self.assertEqual(hit["snippet"]["after"], " says so.")
        self.assertEqual(self.ids("s 1707B"), ["live-2"])
        self.assertEqual(self.ids("06.5"), [])

    def test_a_short_number_prefers_questions(self):
        self.chat(1, question="Is notice due in 30 days?")
        self.chat(2, memo="# M\n\n[Act, s 30.1, line 4](#src=s%2030.1&lines=4-4)\n")
        self.assertEqual([(h["id"], h["match_in"]) for h in self.search("30")],
                         [("live-1", "question"), ("live-2", "citation")])

    def test_link_addresses_are_not_text(self):
        self.chat(memo=f"# M\n\n{SRC_LABOR} [**Rent**](#provision=1)\n")
        for q in ("cols=", "#src=", "%3A", "&lines=", "#provision="):
            with self.subTest(q=q):
                self.assertEqual(self.ids(q), [])

    def test_phrases_across_markdown(self):
        self.chat(memo="# M\n\n> (a) The “employer” shall pay 12–18 **days** late;\n>\n> (b) and give notice.\n")
        for q in ('"employer" shall pay 12-18 days', "late; (b) and give"):
            with self.subTest(q=q):
                hit, = self.search(q)
                self.assertEqual(hit["match_in"], "memo")
                self.assertNotRegex("".join(hit["snippet"].values()), r">|\*\*|\\")
        self.assertEqual(self.search('"employer" shall')[0]["snippet"]["match"], "“employer” shall")

    def test_words_in_different_fields(self):
        self.chat(memo="# M\n\nThe contractor reports incidents.\n")
        hit, = self.search("incidents acquisition")
        self.assertEqual((hit["match_in"], hit["snippet"]["match"]), ("doc", "Acquisition"))
        self.assertEqual(self.ids("incidents nowhere"), [])

    def test_matter_names(self):
        m = matters.create(matters.from_wire({"name": "Kestrelwood"}, partial=False))
        self.chat(doc=f"matter:{m['id']}", matter_title="Kestrelwood")
        self.assertEqual(self.ids("kestrelwood"), ["live-1"])
        matters.update(m["id"], {"name": "Marlowe"})
        self.assertEqual((self.ids("kestrelwood"), self.ids("marlowe")), ([], ["live-1"]))
        matters.delete(m["id"])
        self.assertEqual(self.search("kestrelwood")[0]["doc_title"], "Kestrelwood")

    def test_changes_show_at_once(self):
        path = self.chat()
        self.assertEqual(self.ids("zebra"), [])
        self.req("PATCH", f"/api/chat/{path}", {"title": "Zebra crossing"})
        self.assertEqual(self.search("zebra")[0]["match_in"], "title")
        folder = self.runs / path
        with (folder / "memo.md").open("a", encoding="utf-8") as fh:
            fh.write("\n\n## Follow-up 1: first line\n\nQuokka rules.\n")
        (folder / "followups.jsonl").write_text(json.dumps({"n": 1, "message": "first line\nthen wombats"}) + "\n")
        self.assertEqual((self.ids("quokka"), self.ids("wombats")), (["live-1"], ["live-1"]))
        self.req("DELETE", f"/api/chat/{path}")
        self.assertEqual(self.ids("zebra"), [])

    def test_limits(self):
        self.assertEqual(self.req("GET", "/api/search?q=%20"), (200, {"query": "", "results": []}))
        self.assertEqual(self.req("GET", f"/api/search?q={'x' * 201}")[0], 400)
        self.assertEqual(self.req("GET", "/api/search?q=x", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/api/demo/search?q=x")[0], 404)


if __name__ == "__main__":
    unittest.main()
