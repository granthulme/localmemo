"""Settings on disk, the Savant spend ledger and monthly budget, Word, email, CSV and Excel text, editable file
categories and the extracted-text preview.

No network: Savant and the local models are fakes, and every document is made in memory.
Run: .venv/bin/python -m unittest tests.test_settings_spend_and_ingestion
"""
from __future__ import annotations

import http.client
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
import unittest
import zipfile
from email.message import EmailMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ("app", "harness", "tests")]

import build_map as bm  # noqa: E402
import config  # noqa: E402
import doc_extract as dx  # noqa: E402
import intake  # noqa: E402
import matters  # noqa: E402
import server  # noqa: E402
import settings_store  # noqa: E402
import test_continue_map as tcm  # noqa: E402
import test_matters as tm  # noqa: E402
import usage_ledger  # noqa: E402
from isolation import isolate  # noqa: E402

PRICEY = {"SAVANT_INPUT_USD_PER_M": "1000"}           # so that a small matter costs dollars, as a cap has cents


def wait_until(test, what, seconds=10):
    end = time.monotonic() + seconds
    while not test():
        if time.monotonic() > end:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.01)


def environ(**values):
    """os.environ with these set, or removed when None."""
    kept = {k: v for k, v in os.environ.items() if k not in values}
    return mock.patch.dict(os.environ, {**kept, **{k: v for k, v in values.items() if v is not None}}, clear=True)


class Http(tm.Base):
    """The real request handler over a temporary matters folder."""

    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            h["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        raw = r.read()
        self.headers = r.headers
        conn.close()
        return r.status, (json.loads(raw) if raw else None)

    def prepared(self, name="Lease dispute", text=tcm.LEASE):
        """A matter waiting for approval: (matter id, review id)."""
        mid = self.new(name=name)["id"]
        matters.add_file(mid, "lease.txt", text.encode(), None)
        events = self.run_job(mid, None, tm.FakeNames(tcm.NAMES), approve=False)
        self.assertEqual(events[-1]["kind"], "review_ready", events)
        return mid, events[-1]["reviewId"]


# ------------------------------------------------------------------ settings

class SettingsFile(unittest.TestCase):
    def setUp(self):
        self.tmp = isolate(self)

    def test_defaults_then_saved(self):
        self.assertEqual(settings_store.load_with_meta(), (settings_store.DEFAULTS, False))
        path = self.tmp / "not" / "yet" / "settings.json"
        saved = settings_store.update({"contextWindow": 32768, "monthlyBudgetUsd": 12.346}, path)
        self.assertEqual(saved, {**settings_store.DEFAULTS, "contextWindow": 32768, "monthlyBudgetUsd": 12.35})
        self.assertEqual(settings_store.load_with_meta(path), (saved, True))
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(settings_store.update({"localModel": " qwen3.5:9b "}, path)["contextWindow"], 32768)
        self.assertEqual(settings_store.load(path)["localModel"], "qwen3.5:9b")
        self.assertEqual([p.name for p in path.parent.glob(".settings.*")], [])

    def test_a_damaged_field_or_file_falls_back(self):
        path = settings_store.SETTINGS_PATH
        path.write_text(json.dumps({"contextWindow": 7, "monthlyBudgetUsd": 5, "budgetEnforcement": ["warn"]}))
        self.assertEqual(settings_store.load(), {**settings_store.DEFAULTS, "monthlyBudgetUsd": 5.0})
        path.write_text("{not json")
        self.assertEqual(settings_store.load(), settings_store.DEFAULTS)

    def test_refusals(self):
        for bad in ({"other": 1}, [], {"localModel": ".."}, {"localModel": "a b"}, {"localModel": "a/b"},
                    {"localModel": "x" * 121}, {"localModel": None}, {"contextWindow": 12345},
                    {"contextWindow": True}, {"contextWindow": "65536"}, {"monthlyBudgetUsd": -1},
                    {"monthlyBudgetUsd": math.nan}, {"monthlyBudgetUsd": math.inf}, {"monthlyBudgetUsd": True},
                    {"monthlyBudgetUsd": 100_001}, {"budgetEnforcement": "never"}):
            with self.assertRaises(settings_store.SettingsError, msg=bad):
                settings_store.update(bad)
        self.assertFalse(settings_store.SETTINGS_PATH.exists())

    def test_which_local_model(self):
        with environ(LOCALMEMO_MODEL="env:1b", SAVANT_NAMES_MODEL=None):
            self.assertEqual(config.local_model(), "env:1b")
            settings_store.update({"localModel": "picked:1b"})
            self.assertEqual((config.local_model(), config.server_default_model()), ("picked:1b", "env:1b"))
            self.assertEqual(matters.names_model_name_default(), "picked:1b")
        with environ(SAVANT_NAMES_MODEL="names:1b"):
            self.assertEqual(matters.names_model_name_default(), "names:1b")
        settings_store.update({"localModel": ""})
        with environ(LOCALMEMO_MODEL=None):
            with mock.patch.object(config, "recommendation", return_value={"model": "rec:1b"}):
                self.assertEqual(config.local_model(), "rec:1b")
            with mock.patch.object(config, "recommendation", return_value={"model": None}):
                self.assertEqual(config.local_model(), config.FALLBACK_MODEL)

    def test_no_import_cycle(self):
        for code in ("import config, settings_store", "import settings_store, config",
                     "import doc_extract; assert 'matters' not in sys.modules"):
            out = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, sys.argv[1]); {code}",
                                  str(ROOT / "harness")], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)


class SettingsRoutes(Http):
    def test_get_and_patch(self):
        self.assertEqual(self.req("GET", "/api/settings"), (200, {**settings_store.DEFAULTS, "persisted": False}))
        st, out = self.req("PATCH", "/api/settings", {"budgetEnforcement": "block"})
        self.assertEqual((st, out), (200, {**settings_store.DEFAULTS, "budgetEnforcement": "block", "persisted": True}))
        self.assertEqual(self.req("GET", "/api/settings")[1], out)
        for bad in ({}, {"x": 1}, {"contextWindow": 1}):
            self.assertEqual(self.req("PATCH", "/api/settings", bad)[0], 400, bad)

    def test_only_for_this_computer_and_never_in_the_demo(self):
        for path in ("/api/settings", "/api/usage"):
            self.assertEqual(self.req("GET", path, headers={"Host": "evil.example"})[0], 403)
            self.assertEqual(self.req("GET", path.replace("/api/", "/api/demo/"))[0], 404)
        self.assertEqual(self.req("PATCH", "/api/settings", {"localModel": ""},
                                  {"Origin": "https://evil.example"})[0], 403)

    def test_the_saved_context_window_is_the_one_used(self):
        settings_store.update({"contextWindow": 32768})
        seen = []

        def start(model, *a, **k):
            seen.append(model.num_ctx)
            return "memo"

        def followup(model, *a, **k):
            seen.append(model.num_ctx)
            return {}
        run, runs = "20990101T000000Z-chat", self.tmp / "runs"
        folder = runs / run / "fake_1b" / "live-1"
        folder.mkdir(parents=True)
        (folder / "state.json").write_text("{}")
        (folder / "question.json").write_text(json.dumps({"id": "live-1", "doc": "far", "question": "Q?",
                                                          "model": "fake:1b", "set": "live"}))
        with mock.patch.object(server, "RUNS", runs), \
                mock.patch.object(server, "get_doc", lambda d: SimpleNamespace(title="FAR")), \
                mock.patch.object(server, "_doc_field", lambda *a: "FAR"), \
                mock.patch.object(server.rl, "ollama_show", lambda *a: {}), \
                mock.patch.multiple(server.chat, start=start, followup=followup,
                                    documents_asked=lambda *a: None, classify=lambda *a: ("research", [])):
            idle = lambda: server._research_active is None  # noqa: E731
            st, _ = self.req("POST", "/api/ask", {"doc": "far", "question": "Q?", "model": "fake:1b",
                                                  "contextWindow": 131072})
            self.assertEqual(st, 202)
            wait_until(idle, "the question")
            server.start_followup(run, "fake_1b", "live-1", "And then?")
            wait_until(idle, "the follow-up")
        self.assertEqual(seen, [32768, 32768])

    def test_the_redaction_model_is_settled_when_the_job_starts(self):
        mid = self.new()["id"]
        matters.add_file(mid, "lease.txt", tcm.LEASE.encode(), None)
        settings_store.update({"localModel": "first:1b"})
        asked, begin = [], matters.begin_map

        def changed_meanwhile(*a):
            settings_store.update({"localModel": "second:1b"})
            return begin(*a)

        def names_model(name=None, host=None):
            asked.append(name)
            return tm.FakeNames(tcm.NAMES)
        with environ(SAVANT_NAMES_MODEL=None), mock.patch.object(matters, "begin_map", changed_meanwhile), \
                mock.patch.object(matters, "ollama_names_model", names_model):
            server.start_map_job(mid)
            wait_until(lambda: mid not in matters.ACTIVE, "the redaction")
        self.assertEqual(asked, ["first:1b"])
        self.assertEqual(matters.current_review(mid)["names_model"], "first:1b")


# ------------------------------------------------------------------ the ledger

class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = isolate(self)

    def test_prices(self):
        self.assertEqual((usage_ledger.DEFAULT_INPUT_USD_PER_M, usage_ledger.DEFAULT_OUTPUT_USD_PER_M,
                          usage_ledger.DEFAULT_CACHED_INPUT_USD_PER_M), (0.10, 0.50, 0.01))
        cost = usage_ledger.estimate_cost_usd
        with environ(SAVANT_INPUT_USD_PER_M=None, SAVANT_OUTPUT_USD_PER_M=None, SAVANT_CACHED_INPUT_USD_PER_M=None):
            self.assertEqual(cost(42310, 4120, 0), 0.006291)
            self.assertEqual(cost(1_000_000, 0, 400_000), 0.064)        # cached tokens are part of the input
            self.assertEqual(cost(1_000_000, 0, 9_000_000), 0.01)
        with environ(SAVANT_INPUT_USD_PER_M="2", SAVANT_OUTPUT_USD_PER_M="-1", SAVANT_CACHED_INPUT_USD_PER_M="nan"):
            self.assertEqual(usage_ledger.pricing_rates(),
                             {"inputPerMillion": 2.0, "outputPerMillion": 0.5, "cachedInputPerMillion": 0.01})

    def test_usage_of_a_call(self):
        want = {"input_tokens": 10, "output_tokens": 5, "cached_tokens": 4, "reasoning_tokens": 3, "has_usage": True}
        raw = {"input_tokens": 10, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 4},
               "output_tokens_details": {"reasoning_tokens": 3}}
        self.assertEqual(usage_ledger.extract_usage(raw), want)
        sdk = SimpleNamespace(input_tokens=10, output_tokens=5, input_tokens_details=SimpleNamespace(cached_tokens=4),
                              output_tokens_details=SimpleNamespace(reasoning_tokens=3))
        self.assertEqual(usage_ledger.extract_usage(sdk), want)
        for nothing in (None, {}, {"input_tokens": "many"}):
            self.assertEqual(usage_ledger.extract_usage(nothing), {**dict.fromkeys(want, 0), "has_usage": False})

    def test_record_makes_its_folder_and_damaged_lines_are_skipped(self):
        path = self.tmp / "fresh" / "clone" / "usage.jsonl"
        self.assertEqual(usage_ledger.read_entries(path), [])
        entry = usage_ledger.record(kind="client", operation="client_map", target_id="m-1", model="x",
                                    input_tokens=10, path=path)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n{half a li\n[]\n")
        self.assertEqual(usage_ledger.read_entries(path), [entry])

    def test_no_usage_reported_is_estimated_from_the_text(self):
        e = usage_ledger.record_call(None, kind="client", operation="client_map", target_id="m-1", model="x",
                                     outbound_chars=33)
        self.assertEqual((e["input_tokens"], e["estimated_tokens_only"]), (11, True))

    def test_call_json_reports_every_completed_call(self):
        usage = {"input_tokens": 7, "output_tokens": 2, "input_tokens_details": {"cached_tokens": 3},
                 "output_tokens_details": {"reasoning_tokens": 1}}
        stats, seen = {"input_tokens": 0, "output_tokens": 0}, []
        replies = [("not json", "completed", usage), ('{"entries": []}', "completed", usage)]
        with mock.patch.object(bm, "call_savant", side_effect=replies):
            out = bm.call_json(None, "ask", "high", "T", stats, on_usage=lambda u, n: seen.append((u, n)))
        self.assertEqual(out["entries"], [])
        self.assertEqual([u for u, _ in seen], [usage, usage])
        self.assertEqual(seen[0][1], len("ask"))
        self.assertGreater(seen[1][1], len("ask"))                      # the second also asks for shorter JSON
        self.assertEqual(stats, {"input_tokens": 14, "output_tokens": 4, "cached_tokens": 6, "reasoning_tokens": 2})

    def test_a_build_goes_on_when_its_spend_cannot_be_recorded(self):
        with mock.patch.object(usage_ledger, "record", side_effect=OSError("disk full")), mock.patch("builtins.print"):
            usage_ledger.recorder("public", "public_map", "far", "x")({"input_tokens": 1}, 5)


class SendIsRecorded(tm.Base):
    def entries(self):
        return usage_ledger.read_entries()

    def test_a_map_is_recorded_without_any_name_or_text(self):
        mid = self.new(entities=tm.CONTRACT_ENTITIES)["id"]
        matters.add_file(mid, "Kestrelwood MSA.txt", tm.CONTRACT.encode(), None)
        client = tm.FakeSavant(tm.ANSWER)
        self.assertEqual(self.run_job(mid, client, tm.FakeNames(tm.NAMES))[-1]["kind"], "done")
        e, = self.entries()
        self.assertEqual((e["kind"], e["operation"], e["target_id"], e["model"], e["input_tokens"]),
                         ("client", "client_map", mid, bm.MODEL, 1234))
        self.assertEqual((e["outbound_chars"], e["estimated_tokens_only"]), (len(client.prompts[0]), False))
        self.assertEqual(set(e), {"ts", "kind", "operation", "target_id", "model", "input_tokens", "output_tokens",
                                  "cached_tokens", "reasoning_tokens", "outbound_chars", "estimated_cost_usd",
                                  "estimated_tokens_only", "rates"})
        self.assertNotIn("kestrelwood", usage_ledger.LEDGER_PATH.read_text().lower())
        self.assertEqual(usage_ledger._inflight, {})

    def test_questions_and_going_on_are_recorded_and_estimated_by_what_is_sent(self):
        mid = self.new()["id"]
        matters.add_file(mid, "lease.txt", tcm.LEASE.encode(), None)
        client, names = tcm.Savant(tcm.ASK, tcm.MAP), tm.FakeNames(tcm.NAMES)
        self.run_job(mid, client, names)
        self.assertEqual([e["operation"] for e in self.entries()], ["client_questions"])
        ids = [q["id"] for q in matters.get(mid)["map_questions"]]
        matters.answer_map_questions(mid, {"answers": {ids[0]: "No."}, "skipped": [ids[1]]})
        self.run_job(mid, client, names, approve=False)
        rev = matters.current_review(mid)
        sent = len((rev["_dir"] / "continue.txt").read_text(encoding="utf-8")) \
            + sum(len(json.dumps(x, ensure_ascii=False)) for x in matters._load_turn(mid)["items"])
        tokens = math.ceil(sent / matters.CHARS_PER_TOKEN)
        self.assertEqual(rev["estimated_send_tokens"], tokens)
        summary = matters._review_summary(mid)
        self.assertEqual((summary["estimatedSendTokens"], summary["estimatedCostUsd"]),
                         (tokens, usage_ledger.estimate_cost_usd(tokens)))
        with mock.patch.object(usage_ledger, "reserve_budget", wraps=usage_ledger.reserve_budget) as reserve:
            approved = matters.begin_send(mid, "j", rev["review_id"])
        self.assertEqual(reserve.call_args.args, ("j", tokens))
        matters.run_send(mid, approved, lambda *a, **k: None, client)
        self.assertEqual([e["operation"] for e in self.entries()], ["client_questions", "client_resume"])
        self.assertEqual(matters.get(mid)["map_status"], "mapped")

    def test_a_ledger_error_never_loses_a_paid_map(self):
        mid = self.new()["id"]
        matters.add_file(mid, "lease.txt", tcm.LEASE.encode(), None)
        with mock.patch.object(usage_ledger, "record", side_effect=ValueError("odd usage")):
            events = self.run_job(mid, tm.FakeSavant(tm.ANSWER), tm.FakeNames(tcm.NAMES))
        self.assertEqual(events[-1]["kind"], "done", events)
        self.assertTrue(any("Spend was not recorded" in e.get("text", "") for e in events if e["kind"] == "log"))
        self.assertTrue((matters._folder(mid) / "map.json").is_file())
        self.assertEqual((matters.get(mid)["map_status"], usage_ledger._inflight), ("mapped", {}))


class Usage(Http):
    def test_totals_names_and_months(self):
        mid = self.new(name="Quill v Oakmere")["id"]
        common = {"model": "x", "output_tokens": 0}
        usage_ledger.record(kind="client", operation="client_map", target_id=mid, input_tokens=2_000_000, **common)
        usage_ledger.record(kind="client", operation="client_resume", target_id=mid, input_tokens=1_000_000, **common)
        old = usage_ledger.record(kind="public", operation="public_map", target_id="far", input_tokens=5_000_000, **common)
        lines = usage_ledger.LEDGER_PATH.read_text().splitlines()
        lines[-1] = json.dumps({**old, "ts": "2020-02-03T00:00:00+00:00"})
        usage_ledger.LEDGER_PATH.write_text("\n".join(lines) + "\n")
        st, u = self.req("GET", "/api/usage")
        self.assertEqual(st, 200)
        self.assertEqual({k: u["mtd"][k] for k in ("totalUsd", "clientUsd", "clientCount", "publicUsd", "publicCount",
                                                   "inputTokens", "calls")},
                         {"totalUsd": 0.3, "clientUsd": 0.3, "clientCount": 2, "publicUsd": 0, "publicCount": 0,
                          "inputTokens": 3_000_000, "calls": 2})
        self.assertEqual(u["allTime"], {"totalUsd": 0.8, "calls": 3})
        self.assertEqual([(m["targetId"], m["name"], m["costUsd"], m["calls"]) for m in u["byMatter"]],
                         [(mid, "Quill v Oakmere", 0.3, 2)])
        self.assertEqual([e["operationLabel"] for e in u["entries"]],
                         ["Client matter (resumed map)", "Client matter map", "Public authority map"])
        self.assertEqual(u["entries"][-1]["targetName"], server._doc_field("far", "title"))
        then = self.req("GET", "/api/usage?month=2020-02")[1]
        self.assertEqual((then["mtd"]["publicUsd"], then["mtd"]["calls"]), (0.5, 1))
        for bad in ("2020-13", "2020-2", "", "x"):
            self.assertEqual(self.req("GET", f"/api/usage?month={bad}")[0], 400, bad)
        matters.delete(mid)
        self.assertEqual(self.req("GET", "/api/usage")[1]["byMatter"][0]["name"], "Deleted matter")


# ------------------------------------------------------------------ the monthly budget

class Budget(Http):
    def setUp(self):
        super().setUp()
        p = environ(**PRICEY)
        p.start()
        self.addCleanup(p.stop)
        self.client = tm.FakeSavant(tm.ANSWER)
        p = mock.patch.object(server, "SAVANT_CLIENT_FACTORY", lambda: self.client)
        p.start()
        self.addCleanup(p.stop)

    def approve(self, mid, rid, **more):
        return self.req("POST", f"/api/matters/{mid}/approve", {"reviewId": rid, **more})

    def sent(self, mid):
        wait_until(lambda: mid not in matters.ACTIVE and not usage_ledger._inflight, "the send")
        return matters.get(mid)["map_status"] == "mapped"

    def refused(self, mid, rid, **more):
        st, out = self.approve(mid, rid, **more)
        self.assertEqual((st, out["code"], out["exceeded"]), (409, "budget_exceeded", True))
        self.assertGreater(out["projectedUsd"], out["budgetUsd"])
        self.assertEqual(matters.get(mid)["map_status"], "awaiting_review")       # the review is as it was
        self.assertEqual(matters.current_review(mid)["review_id"], rid)
        self.assertEqual((self.client.prompts, usage_ledger._inflight), ([], {}))

    def test_no_cap(self):
        settings_store.update({"monthlyBudgetUsd": 0, "budgetEnforcement": "block"})
        mid, rid = self.prepared()
        self.assertEqual(self.approve(mid, rid)[0], 202)
        self.assertTrue(self.sent(mid))

    def test_a_soft_cap_asks_first(self):
        settings_store.update({"monthlyBudgetUsd": 0.01})
        mid, rid = self.prepared()
        self.refused(mid, rid)
        self.refused(mid, rid, confirmBudget=False)
        self.assertEqual(self.approve(mid, rid, confirmBudget="yes")[0], 400)
        self.assertEqual(self.approve(mid, rid, other=1)[0], 400)
        self.assertEqual(self.approve(mid, rid, confirmBudget=True)[0], 202)
        self.assertTrue(self.sent(mid))

    def test_a_hard_cap_cannot_be_confirmed_away(self):
        settings_store.update({"monthlyBudgetUsd": 0.01, "budgetEnforcement": "block"})
        mid, rid = self.prepared()
        self.refused(mid, rid)
        self.refused(mid, rid, confirmBudget=True)

    def test_two_sends_at_once_cannot_both_slip_under_the_cap(self):
        (one, rid1), (two, rid2) = self.prepared("One"), self.prepared("Two")
        cost = usage_ledger.estimate_cost_usd(matters._send_tokens(matters.current_review(one)))
        settings_store.update({"monthlyBudgetUsd": round(cost * 1.5, 2), "budgetEnforcement": "block"})
        gate, out = threading.Event(), {}
        self.addCleanup(gate.set)

        def no_client():
            gate.wait(10)
            raise RuntimeError("no connection")

        def work():
            try:
                server.start_send_job(one, rid1)
                try:
                    matters.begin_send(two, "job-two", rid2)
                except matters.MatterError as e:
                    out["while the first is sent"] = (e.status, e.extra.get("code"))
                gate.set()
                wait_until(lambda: not usage_ledger._inflight, "the reservation to be released", 4)
                matters.begin_send(two, "job-two", rid2)
                out["after it failed"] = "allowed"
            except BaseException as e:  # noqa: BLE001 - shown by the assertion below
                out["error"] = repr(e)
        with mock.patch.object(server, "SAVANT_CLIENT_FACTORY", no_client):
            t = threading.Thread(target=work, daemon=True)
            t.start()
            t.join(timeout=5)
            self.assertFalse(t.is_alive(), "a budget or matter lock is stuck")
        self.assertEqual(out, {"while the first is sent": (409, "budget_exceeded"), "after it failed": "allowed"})


# ------------------------------------------------------------------ Word

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"


def archive(parts: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, xml in parts.items():
            zf.writestr(name, xml)
    return buf.getvalue()


def word(tag, inner):
    return f'<w:{tag} xmlns:w="{W}" xmlns:mc="{MC}">{inner}</w:{tag}>'


def run(text):
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def para(text="", inner="", props=""):
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{run(text) if text else ''}{inner}</w:p>"


def table(*rows):
    return "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{c}</w:tc>" for c in r) + "</w:tr>" for r in rows) + "</w:tbl>"


def docx(body, **parts):
    return archive({"word/document.xml": word("document", f"<w:body>{body}</w:body>"),
                    **{f"word/{name}.xml": xml for name, xml in parts.items()}})


NOTED = docx(para("Clause", '<w:r><w:footnoteReference w:id="2"/></w:r><w:r><w:endnoteReference w:id="5"/></w:r>'
                            '<w:r><w:commentReference w:id="0"/></w:r><w:r><w:footnoteReference w:id="0"/></w:r>'),
             footnotes=word("footnotes", f'<w:footnote w:type="separator" w:id="0">{para("---")}</w:footnote>'
                                         f'<w:footnote w:type="continuationSeparator" w:id="1">{para("---")}</w:footnote>'
                                         f'<w:footnote w:id="4">{para("Never cited")}</w:footnote>'
                                         f'<w:footnote w:id="2">{para("First note")}</w:footnote>'),
             endnotes=word("endnotes", f'<w:endnote w:id="5">{para("An endnote")}</w:endnote>'),
             comments=word("comments", '<w:comment w:id="0" w:author="Jane Smith" w:date="2026-03-14T10:00:00Z">'
                                       f'{para("Check this")}</w:comment>'))


class WordText(unittest.TestCase):
    def read(self, data):
        got = matters.extract_document(data, ".docx")
        return got.text, got.warnings

    def refused(self, data):
        with self.assertRaises(matters.MatterError) as cm:
            self.read(data)
        self.assertEqual(cm.exception.status, 422)

    def test_tables_links_headers_and_footers(self):
        text, warnings = self.read(docx(
            para("See ", f"<w:hyperlink>{run('the portal')}</w:hyperlink>")
            + table([para("Fee"), para("100")], [para("Term"), para("Outer") + table([para("a"), para("b")])]),
            header1=word("hdr", para("Privileged") + para("Page 1 of 3")), footer1=word("ftr", para("7") + para("Privileged"))))
        self.assertEqual(text, "See the portal\nFee | 100\nTerm | Outer; a | b\n\n"
                               "--- Document Headers &amp; Footers ---\nPrivileged\n".replace("&amp;", "&"))
        self.assertEqual(warnings, [])
        self.assertNotIn("Headers", self.read(docx(para("x"), footer1=word("ftr", para("Page 2"))))[0])

    def test_notes_are_numbered_as_they_are_first_cited(self):
        text, warnings = self.read(NOTED)
        self.assertEqual(text, "Clause [fn. 1] [en. 1] [comment 1]\n\n"
                               "--- Footnotes ---\n[Footnote 1] First note\n[Footnote 2] Never cited\n\n"
                               "--- Endnotes ---\n[Endnote 1] An endnote\n\n"
                               "--- Comments ---\n[Comment 1 — Jane Smith, 2026-03-14] Check this\n")
        self.assertEqual(len(warnings), 1)
        self.assertIn("1 Word comment(s)", warnings[0])

    def test_notes_without_id_are_ignored(self):
        bad = docx(para("Clause", '<w:r><w:footnoteReference/></w:r>'),
                   footnotes=word("footnotes", f'<w:footnote>{para("Stray")}</w:footnote>'
                                               f'<w:footnote w:id="2">{para("Valid")}</w:footnote>'))
        text, _ = self.read(bad)
        self.assertNotIn("[fn.", text)
        self.assertNotIn("Stray", text)
        self.assertIn("[Footnote 1] Valid", text)

    def test_tracked_changes(self):
        text, (warning,) = self.read(docx(
            para("Keep ", f"<w:ins>{run('added')}</w:ins><w:del><w:r><w:delText>gone</w:delText></w:r></w:del>")
            + para(inner=f"<w:moveFrom>{run('Moved clause')}</w:moveFrom>")
            + para(inner=f"<w:moveTo>{run('Moved clause')}</w:moveTo>")))
        self.assertIn("Keep added", text)
        self.assertNotIn("gone", text)
        self.assertEqual(text.count("Moved clause"), 1)
        self.assertIn("3 unaccepted tracked change(s) (1 insertion, 1 deletion, 1 move)", warning)

    def test_content_controls_and_text_boxes(self):
        box = f"<w:txbxContent>{para('Boxed')}</w:txbxContent>"
        text, _ = self.read(docx(
            table([f"<w:sdt><w:sdtContent>{para('In a control')}</w:sdtContent></w:sdt>", para("Next")])
            + para("Beside", f"<w:r><mc:AlternateContent><mc:Choice><w:drawing>{box}</w:drawing></mc:Choice>"
                             f"<mc:Fallback><w:pict>{box}</w:pict></mc:Fallback></mc:AlternateContent></w:r>")))
        self.assertEqual(text, "In a control | Next\nBeside\nBoxed\n")

    def test_automatic_numbers_are_missed_out_loud(self):
        num = '<w:numPr><w:numId w:val="{}"/></w:numPr>'.format
        styles = word("styles", f'<w:style w:styleId="H1"><w:pPr>{num(5)}</w:pPr></w:style>'
                                '<w:style w:styleId="H2"><w:basedOn w:val="H1"/></w:style>'
                                '<w:style w:styleId="A"><w:basedOn w:val="B"/></w:style>'
                                '<w:style w:styleId="B"><w:basedOn w:val="A"/></w:style>')
        style = '<w:pStyle w:val="{}"/>'.format
        for props, numbered in ((num(3), True), (style("H2"), True), (style("H2") + num(0), False), (style("A"), False)):
            warnings = self.read(docx(para("Rent", props=props), styles=styles))[1]
            self.assertEqual(["1 auto-numbered paragraph(s)" in w for w in warnings], [True] * numbered, props)
        bullets = word("numbering", '<w:abstractNum w:abstractNumId="1"><w:lvl><w:numFmt w:val="bullet"/></w:lvl>'
                                    '</w:abstractNum><w:num w:numId="3"><w:abstractNumId w:val="1"/></w:num>')
        self.assertEqual(self.read(docx(para("Rent", props=num(3)), numbering=bullets))[1], [])

    def test_the_size_limit_is_for_all_parts_together(self):
        self.assertEqual(matters.MAX_DOCX_XML_BYTES, dx.MAX_DOCX_XML_BYTES)
        self.refused(tm.docx_bytes(["x"], big=True))
        data = docx(para("Short"), styles=word("styles", " " * 2000))
        with mock.patch.object(dx, "MAX_DOCX_XML_BYTES", 1000):
            self.refused(data)
            self.assertEqual(self.read(docx(para("Short")))[0], "Short\n")

    def test_not_a_word_file(self):
        self.refused(b"PK nonsense")
        self.refused(archive({"other.xml": "<a/>"}))
        self.refused(archive({"word/document.xml": "<broken"}))


class ReadAgain(tm.Base):
    def setUp(self):
        super().setUp()
        self.mid = self.new()["id"]
        self.client = tm.FakeSavant(tm.ANSWER)

    def legacy(self, data, text):
        """The file as an older version stored it, in a mapped matter."""
        fid = matters.add_file(self.mid, "MSA.docx", data, None)[0]["id"]
        m = matters.get(self.mid)
        f, = m["files"]
        del f["extract_version"], f["text_sha256"]
        f.pop("extract_warnings", None)
        f["chars"] = len(text)
        matters._save(m)
        (matters._folder(self.mid) / "text" / f"{fid}.txt").write_text(text, encoding="utf-8")
        self.map()
        return fid

    def map(self):
        events = self.run_job(self.mid, self.client)
        self.assertEqual(events[-1]["kind"], "done", events)
        return events[-1]

    def wire(self):
        w = matters.to_wire(matters.get(self.mid))
        return w["mapStatus"], w["askable"], w["files"][0]["legacyDocx"]

    def test_new_text_needs_a_new_map(self):
        fid = self.legacy(NOTED, "Clause\n")
        self.assertEqual(self.wire(), ("mapped", True, True))
        m = matters.get(self.mid)
        self.assertEqual(m["map_hash"], matters.matter_hash(m, "fake-model"))
        m, changed = matters.reextract_file(self.mid, fid)
        self.assertTrue(changed)
        self.assertEqual(self.wire(), ("needs_remap", False, False))
        self.assertIn("Word comment", matters.to_wire(m)["files"][0]["extractWarnings"][0])
        self.assertIn("[Footnote 1] First note", (matters._folder(self.mid) / "text" / f"{fid}.txt").read_text())
        self.assertFalse(self.map().get("skipped"))
        self.assertEqual(len(self.client.prompts), 2)

    def test_the_same_text_keeps_the_map(self):
        fid = self.legacy(docx(para("1. Rent") + para("Pay it.")), "1. Rent\nPay it.\n")
        self.assertFalse(matters.reextract_file(self.mid, fid)[1])
        self.assertEqual(self.wire(), ("mapped", True, False))
        self.assertTrue(self.map().get("skipped"))

    def test_removed_and_added_again_is_mapped_again(self):
        fid = self.legacy(NOTED, "Clause\n")
        matters.remove_file(self.mid, fid)
        matters.add_file(self.mid, "MSA.docx", NOTED, None)
        self.assertFalse(self.map().get("skipped"))
        self.assertEqual(len(self.client.prompts), 2)

    def test_refusals(self):
        def status(fid):
            with self.assertRaises(matters.MatterError) as cm:
                matters.reextract_file(self.mid, fid)
            return cm.exception.status
        txt = matters.add_file(self.mid, "a.txt", b"Text", None)[0]["id"]
        word_file = matters.add_file(self.mid, "b.docx", NOTED, None)[0]["id"]
        self.assertEqual((status(txt), status("f-" + "0" * 16), status("../x")), (400, 404, 404))
        (matters._folder(self.mid) / "files" / f"{word_file}.docx").unlink()
        self.assertEqual(status(word_file), 409)
        matters.begin_map(self.mid, "live")
        self.assertEqual(status(word_file), 409)


# ------------------------------------------------------------------ email and CSV

def mail(**headers):
    m = EmailMessage()
    for k, v in {"From": "Ann <ann@x.example>", "To": "bo@x.example", "Subject": "Refund", **headers}.items():
        m[k] = v
    return m


class EmailText(unittest.TestCase):
    def read(self, m):
        got = matters.extract_document(m.as_bytes(), ".eml")
        return got.text, got.warnings

    def test_headers_and_the_plain_version(self):
        m = mail(Date="Sat, 14 Mar 2026 10:00:00 +0000")
        m.set_content("Plain body")
        m.add_alternative("<p>Html body</p>", subtype="html")
        text, warnings = self.read(m)
        self.assertEqual(text, "From: Ann <ann@x.example>\nTo: bo@x.example\nDate: Sat, 14 Mar 2026 10:00:00 +0000\n"
                               "Subject: Refund\n\nPlain body\n")
        self.assertEqual(warnings, [])

    def test_html_only(self):
        m = mail()
        m.set_content("<style>x{}</style><p>Html body</p>", subtype="html")
        text = self.read(m)[0]
        self.assertTrue(text.endswith("\n\nHtml body\n"), text)

    def test_a_plain_footer_does_not_hide_an_html_body(self):
        m = MIMEMultipart("mixed")
        m["Subject"] = "Refund"
        m.attach(MIMEText("<p>Html body</p>", "html"))
        m.attach(MIMEText("Disclaimer", "plain"))
        text = self.read(m)[0]
        self.assertIn("Html body", text)
        self.assertIn("Disclaimer", text)

    def test_attachments_are_listed_and_never_opened(self):
        inner = mail(Subject="Inner subject")
        inner.set_content("Inner body")
        m = mail()
        m.set_content("Outer body")
        m.add_attachment(b"\x00\x01", maintype="application", subtype="pdf", filename="scan.pdf")
        m.add_attachment(inner)
        text, (warning,) = self.read(m)
        self.assertIn("Outer body", text)
        self.assertIn("Attachments: scan.pdf, Attached email: Inner subject", text)
        self.assertNotIn("Inner body", text)
        self.assertIn("2 attachment(s)", warning)

    def test_too_many_parts(self):
        m = MIMEMultipart("mixed")
        for i in range(5):
            m.attach(MIMEText(f"part {i}", "plain"))
        with mock.patch.object(dx, "MAX_EMAIL_PARTS", 3):               # the container counts as one
            text, (warning,) = self.read(m)
        self.assertIn("part 1", text)
        self.assertNotIn("part 2", text)
        self.assertIn("more than 3 MIME parts", warning)

    def test_nothing_in_it(self):
        with self.assertRaises(matters.MatterError) as cm:
            matters.extract_document(b"\n\n", ".eml")
        self.assertEqual(cm.exception.status, 422)


class CsvText(unittest.TestCase):
    def read(self, data):
        got = matters.extract_document(data, ".csv")
        return got.text, got.warnings

    def test_rows(self):
        self.assertEqual(self.read(b'a,b\n\n,\n1,"x\ny"\n'), ("a | b\n1 | x y\n", []))
        self.assertEqual(self.read(b"a;b\n1;2\n")[0], "a | b\n1 | 2\n")

    def test_limits(self):
        with mock.patch.object(dx, "MAX_CSV_ROWS", 2):
            text, (warning,) = self.read(b"a,b\n1,2\n3,4\n")
        self.assertEqual(text, "a | b\n1 | 2\n")
        self.assertIn("more than 2 rows", warning)
        with self.assertRaises(matters.MatterError) as cm:
            self.read(b"a,b\n" + b"x" * 131_073 + b",1\n")
        self.assertEqual(cm.exception.status, 422)


# ------------------------------------------------------------------ Excel

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
STYLES = (f'<styleSheet xmlns="{S}"><numFmts><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd"/>'
          '<numFmt numFmtId="165" formatCode="[h]:mm"/></numFmts><cellXfs>'
          + "".join(f'<xf numFmtId="{n}"/>' for n in (0, 14, 164, 165, 46, 20, 22)) + "</cellXfs></styleSheet>")
DATE, CUSTOM_DATE, CUSTOM_LONG, LONG, CLOCK, BOTH = range(1, 7)          # their places in cellXfs


def cell(value, style=None, ref="", kind=""):
    attrs = "".join(f' {k}="{v}"' for k, v in (("r", ref), ("s", style), ("t", kind)) if v not in ("", None))
    return f"<c{attrs}><v>{value}</v></c>"


def sheet(*rows, cols=""):
    return (f'<worksheet xmlns="{S}">{cols}<sheetData>'
            + "".join(r if r.startswith("<row") else f"<row>{r}</row>" for r in rows) + "</sheetData></worksheet>")


def xlsx(sheets, props="", styles=STYLES, strings=None):
    """`sheets`: (name, state, xml), stored in the opposite order, so only workbook.xml gives the right one."""
    n = len(sheets)
    parts = {"xl/workbook.xml": f'<workbook xmlns="{S}" xmlns:r="{R}">{props}<sheets>' + "".join(
        f'<sheet name="{name}" sheetId="{i}"{f" state={chr(34)}{state}{chr(34)}" if state else ""} r:id="rId{i}"/>'
        for i, (name, state, _) in enumerate(sheets, 1)) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": "<Relationships>" + "".join(
            f'<Relationship Id="rId{i}" Target="worksheets/sheet{n + 1 - i}.xml"/>' for i in range(1, n + 1))
        + "</Relationships>"}
    parts.update({f"xl/worksheets/sheet{n + 1 - i}.xml": xml for i, (_, _, xml) in enumerate(sheets, 1)})
    if styles:
        parts["xl/styles.xml"] = styles
    if strings:
        parts["xl/sharedStrings.xml"] = strings
    return archive(parts)


class ExcelText(unittest.TestCase):
    def read(self, data):
        got = matters.extract_document(data, ".xlsx")
        return got.text, got.warnings

    def one(self, *rows, **kw):
        text, warnings = self.read(xlsx([("Data", "", sheet(*rows))], **kw))
        self.assertTrue(text.startswith("=== Sheet: Data ===\n"), text)
        return text.split("\n")[1:-1], warnings

    def test_sheets_strings_and_empty_columns(self):
        strings = f'<sst xmlns="{S}"><si><t>Plain</t></si><si><r><t>Rich </t></r><r><t>text</t></r></si></sst>'
        text, warnings = self.read(xlsx([
            ("Zeta", "", sheet(cell(0, ref="A1", kind="s") + cell(1, ref="C1", kind="s"))),
            ("Alpha", "", sheet('<c t="inlineStr"><is><t>Inline</t></is></c>' + cell(1, kind="b") + cell(0, kind="b"))),
        ], strings=strings))
        self.assertEqual(text, "=== Sheet: Zeta ===\nPlain |  | Rich text\n\n"
                               "=== Sheet: Alpha ===\nInline | TRUE | FALSE\n")
        self.assertEqual(warnings, [])

    def test_a_formula_without_a_value(self):
        rows, (warning,) = self.one("<c><f>SUM(A1:A2)</f></c>" + cell(3))
        self.assertEqual(rows, [" | 3"])
        self.assertIn("1 formula cell(s)", warning)

    def test_dates_times_and_durations(self):
        rows, warnings = self.one(
            cell(46095, DATE) + cell(46095, CUSTOM_DATE) + cell(46095.5, BOTH), cell(1.25, CUSTOM_LONG)
            + cell(1.25, LONG) + cell(0.25, LONG), cell(0.375, CLOCK) + cell(1234.5) + cell(46095, 0),
            cell(1, DATE) + cell(59, DATE) + cell(61, DATE))
        self.assertEqual(rows, ["2026-03-14 | 2026-03-14 | 2026-03-14 12:00:00", "30:00:00 | 30:00:00 | 06:00:00",
                                "09:00:00 | 1234.5 | 46095", "1900-01-01 | 1900-02-28 | 1900-03-01"])
        self.assertEqual(warnings, [])
        self.assertEqual(self.one(cell(0, DATE), props='<workbookPr date1904="1"/>')[0], ["1904-01-01"])

    def test_impossible_dates_and_unknown_styles(self):
        rows, (warning,) = self.one(cell(0, DATE) + cell(-5, DATE) + cell(99999999, DATE), cell("After", kind="str"))
        self.assertEqual(rows, ["0 | -5 | 99999999", "After"])
        self.assertIn("3 date cell(s)", warning)
        rows, (warning,) = self.one(cell(46095, 99))
        self.assertEqual(rows, ["46095"])
        self.assertIn("styles could not be resolved", warning)
        self.assertIn("styles could not be resolved", self.one(cell(46095, 1), styles="<broken")[1][0])

    def test_hidden_content_is_kept_and_said(self):
        text, (warning,) = self.read(xlsx([
            ("Shown", "", sheet(cell("a", kind="str") + cell("b", kind="str"),
                                f'<row hidden="1">{cell("c", kind="str")}</row>',
                                cols='<cols><col min="2" max="16384" hidden="1"/></cols>')),
            ("Costs", "hidden", sheet(cell(7))), ("Deep", "veryHidden", sheet(cell(8)))]))
        self.assertIn("a | b\n[hidden row] c\n", text)
        self.assertIn("=== Sheet: Costs (hidden) ===\n7", text)
        self.assertIn("=== Sheet: Deep (very hidden) ===\n8", text)
        self.assertIn("2 hidden sheets, 1 hidden row, 1 hidden column", warning)

    def test_limits(self):
        rows = [cell(i) for i in range(5)]
        with mock.patch.object(dx, "MAX_XLSX_ROWS", 2):
            got, (warning,) = self.one(*rows)
        self.assertEqual((got, "more than 2 rows" in warning), (["0", "1"], True))
        with mock.patch.object(dx, "MAX_XLSX_CELLS", 3):
            got, (warning,) = self.one(*rows)
        self.assertEqual((got, "more than 3 cells" in warning), (["0", "1", "2"], True))
        with mock.patch.object(dx, "MAX_XLSX_COLS", 2):
            got, (warning,) = self.one("".join(rows))
        self.assertEqual((got, "more than 2 columns" in warning), (["0 | 1"], True))
        for bad in (b"no", archive({"xl/workbook.xml": f'<workbook xmlns="{S}"/>'})):
            with self.assertRaises(matters.MatterError) as cm:
                self.read(bad)
            self.assertEqual(cm.exception.status, 422)
        with mock.patch.object(dx, "MAX_XLSX_XML_BYTES", 100), self.assertRaises(matters.MatterError) as cm:
            self.one(*rows)
        self.assertEqual(cm.exception.status, 422)


class AnyFile(tm.Base):
    def test_too_much_text_is_refused_not_cut(self):
        with mock.patch.object(dx, "MAX_EXTRACTED_CHARS", 5):
            self.assertEqual(matters.extract_text(b"12345", ".txt"), "12345\n")
            for data, ext in ((b"123456", ".txt"), (b"<p>123456</p>", ".html"), (b"123,456", ".csv"),
                              (tm.pdf_bytes("Liability"), ".pdf")):
                with self.assertRaises(matters.MatterError) as cm:
                    matters.classify(data, ext)
                self.assertEqual(cm.exception.status, 422, ext)

    def test_outlook_files_and_categories(self):
        with self.assertRaises(matters.MatterError) as cm:
            matters.add_file(self.new()["id"], "note.msg", b"x", None)
        self.assertEqual(cm.exception.status, 415)
        self.assertIn(".eml or PDF", cm.exception.message)
        self.assertEqual([matters.infer_category(n) for n in ("inbox.eml", "costs.xlsx", "Schedule 2.csv")],
                         ["Discovery / Exhibits", "Discovery / Exhibits", "Contract / Agreement"])

    def test_warnings_are_kept_with_the_file(self):
        mid = self.new()["id"]
        matters.add_file(mid, "MSA.docx", NOTED, None)
        f, = matters.to_wire(matters.get(mid))["files"]
        self.assertEqual((f["legacyDocx"], len(f["extractWarnings"])), (False, 1))


# ------------------------------------------------------------------ categories and the preview

class FileRoutes(Http):
    def setUp(self):
        super().setUp()
        self.mid = self.new()["id"]

    def add(self, name, data):
        fid = matters.add_file(self.mid, name, data, None)[0]["id"]
        return f"/api/matters/{self.mid}/files/{fid}"

    def test_category_and_redaction(self):
        url = self.add("lease.txt", tcm.LEASE.encode())
        st, out = self.req("PATCH", url, {"category": "Statute / Regulation"})
        self.assertEqual((st, out["matter"]["files"][0]["category"]), (200, "Statute / Regulation"))
        f = self.req("PATCH", url, {"category": "Contract / Agreement", "skipRedaction": True})[1]["matter"]["files"][0]
        self.assertEqual((f["category"], f["skipRedaction"]), ("Contract / Agreement", True))
        for bad in ({}, {"category": "Other"}, {"category": None}, {"category": intake.CATEGORY}, {"name": "x"},
                    {"category": "Contract / Agreement", "x": 1}, {"skipRedaction": 1}):
            self.assertEqual(self.req("PATCH", url, bad)[0], 400, bad)
        self.assertEqual(self.req("PATCH", url[:-1] + "zz", {"category": "Contract / Agreement"})[0], 404)

    def test_a_new_category_drops_the_review_and_the_old_one_restores_the_map(self):
        url = self.add("lease.txt", tcm.LEASE.encode())
        before = matters.get(self.mid)["files"][0]["category"]
        names, client = tm.FakeNames(tcm.NAMES), tm.FakeSavant(tm.ANSWER)
        self.run_job(self.mid, None, names, approve=False)
        same = self.req("PATCH", url, {"category": before})[1]["matter"]
        self.assertEqual(same["mapStatus"], "awaiting_review")                     # no change: the review stays
        m = self.req("PATCH", url, {"category": "Pleadings & Motions"})[1]["matter"]
        self.assertEqual((m["mapStatus"], m["review"]), ("needs_remap", None))
        self.req("PATCH", url, {"category": before})
        self.assertEqual(self.run_job(self.mid, client, names)[-1]["kind"], "done")
        m = self.req("PATCH", url, {"category": "Pleadings & Motions"})[1]["matter"]
        self.assertEqual((m["mapStatus"], m["askable"]), ("needs_remap", False))
        self.req("PATCH", url, {"category": before})
        self.assertTrue(self.run_job(self.mid, client, names)[-1].get("skipped"))
        self.assertEqual(len(client.prompts), 1)

    def test_the_users_own_answers_keep_their_category(self):
        matters.set_intake(self.mid, {"answers": {intake.IDS[0]: "Ann."}, "skipped": []})
        fid = matters.get(self.mid)["files"][0]["id"]
        url = f"/api/matters/{self.mid}/files/{fid}"
        self.assertEqual(self.req("PATCH", url, {"category": "Contract / Agreement"})[0], 409)
        self.assertEqual(self.req("PATCH", url, {"skipRedaction": True})[0], 409)

    def test_read_again_route(self):
        url = self.add("MSA.docx", NOTED)
        st, out = self.req("POST", url + "/reextract")
        self.assertEqual((st, out["changed"], out["matter"]["id"]), (200, False, self.mid))
        self.assertEqual(self.req("POST", self.add("a.txt", b"Text") + "/reextract")[0], 400)

    def test_windows_and_search(self):
        url = self.add("long.txt", "".join(f"Line {n} of the lease\n" for n in range(1, 501)).encode()) + "/text"
        st, w = self.req("GET", url)
        self.assertEqual((st, w["total"], w["first"], w["last"], len(w["lines"])), (200, 500, 1, 200, 200))
        self.assertEqual((w["name"], w["hasRaw"], w["extractWarnings"], "matches" in w), ("long.txt", False, [], False))
        self.assertEqual(self.headers["Cache-Control"], "no-store")
        w = self.req("GET", url + "?from=499&count=10")[1]
        self.assertEqual((w["first"], w["last"], w["lines"]), (499, 500, ["Line 499 of the lease", "Line 500 of the lease"]))
        self.assertEqual(self.req("GET", url + "?from=-3&count=1")[1]["first"], 1)
        w = self.req("GET", url + "?count=1&q=LINE%2049")[1]
        self.assertEqual((w["matchesTotal"], w["matches"][0]), (11, {"line": 49, "text": "Line 49 of the lease"}))
        w = self.req("GET", url + "?q=lease")[1]
        self.assertEqual((w["matchesTotal"], len(w["matches"])), (500, 100))
        for bad in ("?from=x", "?count=0", "?count=1.5", "?q=" + "a" * 201):
            self.assertEqual(self.req("GET", url + bad)[0], 400, bad)
        long = self.add("wide.txt", b"a" * 1000 + b" needle " + b"b" * 1000) + "/text?q=needle"
        hit, = self.req("GET", long)[1]["matches"]
        self.assertIn("needle", hit["text"])
        self.assertLessEqual(len(hit["text"]), 240)

    def test_only_a_line_feed_ends_a_line_as_in_the_document_view(self):
        text = "1. RENT\nPay\x0con time.\n2. TERM\nOne\u2028year.\nThe end.\n"
        url = self.add("odd.txt", text.encode())
        w = self.req("GET", url + "/text")[1]
        self.assertEqual(w["lines"], text.split("\n")[:-1])
        self.assertEqual(self.run_job(self.mid, tm.FakeSavant(tm.ANSWER))[-1]["kind"], "done")
        shown = server.document(f"matter:{self.mid}", "D1", 1, 50)
        self.assertEqual(shown["lines"][:w["total"]], w["lines"])

    def test_files_that_have_no_text_yet(self):
        url = self.add("lease.txt", tcm.LEASE.encode())
        for status in ("reading", "failed"):
            m = matters.get(self.mid)
            m["files"][0]["text_status"] = status
            matters._save(m)
            self.assertEqual(self.req("GET", url + "/text")[0], 409)
        base = f"/api/matters/{self.mid}/files"
        self.assertEqual(self.req("GET", f"{base}/f-{'0' * 16}/text")[0], 404)
        self.assertEqual(self.req("GET", f"/api/matters/m-{'0' * 12}/files/f-{'0' * 16}/text")[0], 404)


if __name__ == "__main__":
    unittest.main()
