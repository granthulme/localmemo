"""Background research jobs: cancelling, the single research slot, the job routes and the event stream.

Fake local models behind the real run_branches.Model, and stub servers on the loopback: no Ollama and no
network. Run: .venv/bin/python -m unittest tests.test_jobs
"""
from __future__ import annotations

import errno
import http.client
import inspect
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "harness"))
sys.path.insert(0, str(ROOT / "tests"))

import chat  # noqa: E402
import matters  # noqa: E402
import memo_pipeline as mp  # noqa: E402
import run_branches as rb  # noqa: E402
import run_local as rl  # noqa: E402
import server  # noqa: E402
import test_matter_ask as tma  # noqa: E402
from isolation import isolate  # noqa: E402
from test_chat import HAVE_FAR, fake_chat_fn, far  # noqa: E402

THIN = "Can they do that?"         # names no subject: answered without reading the document, so an ask is quick
FETCH = "52.204-25(d)"
CHAT_FILES = ("state.json", "memo.md", "followups.jsonl")


def wait_for(test, what="condition", seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


# ------------------------------------------------------------------ the token and the transport

class Token(unittest.TestCase):
    def test_check_raises_once_cancelled(self):
        t = rl.CancelToken()
        t.check()
        self.assertFalse(t.is_cancelled())
        t.cancel()
        self.assertTrue(t.is_cancelled())
        with self.assertRaises(rl.CancelledError):
            t.check()

    def test_abortable_fires_at_once_when_already_cancelled(self):
        t, fired = rl.CancelToken(), []
        t.cancel()
        with self.assertRaises(rl.CancelledError):
            with t.abortable(lambda: fired.append(1)):
                self.fail("the block must not run")
        self.assertEqual(fired, [1])

    def test_abortable_unregisters_on_exit(self):
        t, fired = rl.CancelToken(), []
        with t.abortable(lambda: fired.append(1)):
            pass
        t.cancel()
        self.assertEqual(fired, [])

    def test_every_callback_runs_even_if_one_fails(self):
        t, fired = rl.CancelToken(), []

        def bad():
            raise OSError("already closed")

        with t.abortable(bad), t.abortable(lambda: fired.append(1)):
            t.cancel()
        self.assertEqual(fired, [1])


class Transport(unittest.TestCase):
    """ollama_chat with a token, against a stub server whose reply each test chooses."""

    def setUp(self):
        self.reached, self.release = threading.Event(), threading.Event()
        test = self

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                test.reply(self)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.host = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def reply(self, h):
        body = b'{"message": {"content": "hi"}}'
        h.send_response(200)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def start_call(self, token):
        out = {}

        def run():
            try:
                out["result"] = rl.ollama_chat(self.host, {}, 30, cancel_token=token)
            except Exception as exc:  # noqa: BLE001
                out["error"] = exc

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t, out

    def cancel_and_check(self, token, thread, out):
        started = time.monotonic()
        token.cancel()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 1)
        self.assertIsInstance(out.get("error"), rl.CancelledError, out)

    def test_reply_is_returned(self):
        self.assertEqual(rl.ollama_chat(self.host, {}, 5, cancel_token=rl.CancelToken()),
                         {"message": {"content": "hi"}})

    def test_cancel_while_headers_are_stalled(self):
        def reply(h):
            self.reached.set()
            self.release.wait(20)

        self.reply = reply
        token = rl.CancelToken()
        thread, out = self.start_call(token)
        self.assertTrue(self.reached.wait(5))
        self.cancel_and_check(token, thread, out)

    def test_cancel_while_the_body_is_stalled(self):
        def reply(h):
            h.wfile.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 1000\r\n\r\n{\"mess")
            h.wfile.flush()
            self.reached.set()
            self.release.wait(20)

        self.reply = reply
        token = rl.CancelToken()
        thread, out = self.start_call(token)
        self.assertTrue(self.reached.wait(5))
        time.sleep(0.2)                              # let the client get into response.read()
        self.cancel_and_check(token, thread, out)

    def test_cancel_during_connect(self):
        connecting = threading.Event()

        def connect(sock, address):
            connecting.set()
            wait_for(lambda: sock.fileno() == -1, "the socket to be closed", 5)
            raise OSError(errno.EBADF, "closed")

        token = rl.CancelToken()
        with mock.patch.object(socket.socket, "connect", connect), \
                mock.patch.object(http.client.HTTPConnection, "request") as request:
            thread, out = self.start_call(token)
            self.assertTrue(connecting.wait(5))
            self.cancel_and_check(token, thread, out)
        request.assert_not_called()

    def test_falls_through_to_the_next_address(self):
        with socket.socket() as s:                   # a port nothing listens on
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p)) for p in (closed, self.port)]
        with mock.patch.object(socket, "getaddrinfo", return_value=found):
            out = rl._post_json_abortable(self.host, "/api/chat", {}, 5, rl.CancelToken())
        self.assertEqual(out, {"message": {"content": "hi"}})

    def test_errors_without_a_cancel_are_unchanged(self):
        def reply(h):
            h.send_response(500)
            h.send_header("Content-Length", "4")
            h.end_headers()
            h.wfile.write(b"boom")

        self.reply = reply
        with self.assertRaises(rl.OllamaHTTPError) as e:
            rl.ollama_chat(self.host, {}, 5, cancel_token=rl.CancelToken())
        self.assertEqual((e.exception.status, e.exception.body), (500, "boom"))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        with self.assertRaises(ConnectionError):
            rl.ollama_chat(f"http://127.0.0.1:{closed}", {}, 5, cancel_token=rl.CancelToken())


# ------------------------------------------------------------------ the model and the pipeline

def model_with(chat_fn, token=None):
    return rb.Model("fake:1b", "http://127.0.0.1:1", 65536, chat_fn=chat_fn, cancel_token=token)


class ModelCancel(unittest.TestCase):
    def test_three_argument_chat_fn_works_with_a_token(self):
        m = model_with(fake_chat_fn, rl.CancelToken())
        self.assertIn("relevant", m.chat("s", "u", json_mode=True, max_tokens=10))
        self.assertEqual(m.calls, 1)
        self.assertEqual(len(inspect.signature(server._local_model).parameters), 1)

    def test_cancelled_call_is_not_counted_or_traced(self):
        token = rl.CancelToken()

        def cancelled_meanwhile(host, payload, timeout=0):
            token.cancel()
            return fake_chat_fn(host, payload)

        with tempfile.TemporaryDirectory() as tmp:
            m = model_with(cancelled_meanwhile, token)
            m.trace_path = Path(tmp) / "trace.jsonl"
            with self.assertRaises(rl.CancelledError):
                m.chat("s", "u", json_mode=True, max_tokens=10)
            self.assertEqual((m.calls, m.output_tokens, m.trace_path.exists()), (0, 0, False))


@unittest.skipUnless(HAVE_FAR, "needs documents/.extracted/far.txt (committed)")
class PipelineCancel(unittest.TestCase):
    def test_cancel_in_the_last_unit_of_build(self):
        question = "Which contracting officer approvals are required before award?"
        counted = model_with(fake_chat_fn)
        mp.build(counted, far(), question, max_read_chars=20_000)
        token, calls, inside = rl.CancelToken(), [], []

        def cancel_on_last(host, payload, timeout=0):
            calls.append(1)
            if len(calls) == counted.calls:
                inside.extend(f.function for f in inspect.stack())
                token.cancel()
            return fake_chat_fn(host, payload)

        with self.assertRaises(rl.CancelledError):
            mp.build(model_with(cancel_on_last, token), far(), question, max_read_chars=20_000)
        self.assertEqual(len(calls), counted.calls)
        self.assertIn("fill_form", inside)

    def test_cancel_in_a_fetch_follow_up_changes_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "20990101T000000Z-chat" / "fake_1b" / "live-x"
            chat.start(model_with(quick_reply), far(), "far", THIN, folder, "live-x", "fake:1b")
            chat.followup(model_with(quick_reply), far(), folder, FETCH)
            before = {n: (folder / n).read_bytes() for n in CHAT_FILES}
            token, inside = rl.CancelToken(), []

            def cancel_now(host, payload, timeout=0):
                inside.extend(f.function for f in inspect.stack())
                token.cancel()
                return quick_reply(host, payload)

            with self.assertRaises(rl.CancelledError):
                chat.followup(model_with(cancel_now, token), far(), folder, "52.204-21")
            self.assertIn("supplement", inside)
            self.assertEqual({n: (folder / n).read_bytes() for n in CHAT_FILES}, before)


# ------------------------------------------------------------------ the server

def quick_reply(host, payload, timeout=0):
    reply = {"type": "unclear", "relevant": "yes", "findings": [], "pointers": [], "items": []}
    return {"message": {"content": json.dumps(reply)}, "prompt_eval_count": 1, "eval_count": 1}


class Script:
    """A local model whose calls wait at a gate, and that can fail at one call."""

    def __init__(self, held=False, fail_on=None):
        self.entered, self.gate, self.calls, self.fail_on = threading.Event(), threading.Event(), 0, fail_on
        if not held:
            self.gate.set()

    def __call__(self, host, payload, timeout=0):
        self.calls += 1
        self.entered.set()
        self.gate.wait(20)
        if self.calls == self.fail_on:
            raise RuntimeError("the model broke")
        return quick_reply(host, payload)


class ServerCase(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.runs = self.tmp / "runs"
        self.runs.mkdir()
        self.script = Script()
        for p in (mock.patch.object(server, "RUNS", self.runs),
                  mock.patch.object(server, "_local_model", lambda name: model_with(self.script))):
            p.start()
            self.addCleanup(p.stop)
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.addCleanup(self.drain)                  # runs first

    def drain(self):
        self.script.gate.set()
        wait_for(lambda: server._research_active is None, "the research slot to be free")

    def hold(self, **kw):
        self.script = Script(held=True, **kw)
        return self.script

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        data = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, body=data, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
        r = conn.getresponse()
        raw = r.read()
        conn.close()
        return r.status, json.loads(raw)

    def ask(self, question=THIN):
        return self.req("POST", "/api/ask", {"doc": "far", "question": question, "model": "fake:1b"})

    def follow(self, name, message=FETCH):
        return self.req("POST", f"/api/chat/20990101T000000Z-chat/fake_1b/{name}/followup", {"message": message})

    def cancel(self, job):
        return self.req("POST", f"/api/jobs/{job}/cancel")

    def make_chat(self, name):
        folder = self.runs / "20990101T000000Z-chat" / "fake_1b" / name
        chat.start(model_with(quick_reply), far(), "far", THIN, folder, name, "fake:1b")
        chat.followup(model_with(quick_reply), far(), folder, FETCH)
        return folder

    def stream(self, job, last=None):
        """(id, event) pairs as they arrive, until the server ends the stream."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        if last is not None:
            headers["Last-Event-ID"] = str(last)
        conn.request("GET", f"/api/jobs/{job}/events", headers=headers)
        r = conn.getresponse()
        try:
            n = None
            for line in r:
                text = line.decode().rstrip("\n")
                if text.startswith("id: "):
                    n = int(text[4:])
                elif text.startswith("data: "):
                    yield n, json.loads(text[6:])
        finally:
            conn.close()

    def events(self, job, last=None):
        return list(self.stream(job, last))

    def finished(self, job):
        wait_for(lambda: server._jobs[job]["done"], "the job to finish")
        return server._jobs[job]


@unittest.skipUnless(HAVE_FAR, "needs documents/.extracted/far.txt (committed)")
class OneAtATime(ServerCase):
    def assert_busy(self, reply, job, kind):
        status, data = reply
        self.assertEqual((status, data.get("job"), data.get("kind")), (409, job, kind), data)
        self.assertEqual(data["meta"]["doc"], "far")
        self.assertTrue(data["meta"]["doc_title"])

    def test_while_an_ask_runs(self):
        self.make_chat("live-a")
        self.hold()
        job = self.ask()[1]["job"]
        jobs = set(server._jobs)
        self.assert_busy(self.ask("Another?"), job, "ask")
        self.assert_busy(self.follow("live-a"), job, "ask")
        self.assertEqual(set(server._jobs), jobs)

    def test_while_a_follow_up_runs(self):
        self.make_chat("live-a")
        self.make_chat("live-b")
        self.hold()
        job = self.follow("live-a")[1]["job"]
        self.assert_busy(self.ask(), job, "followup")
        self.assert_busy(self.follow("live-b"), job, "followup")
        self.assert_busy(self.follow("live-a"), job, "followup")

    def test_two_at_the_same_moment(self):
        self.hold()
        barrier, replies = threading.Barrier(2), []

        def post():
            barrier.wait(5)
            replies.append(self.ask())

        threads = [threading.Thread(target=post) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        self.assertEqual(sorted(s for s, _ in replies), [202, 409])
        won, lost = sorted(replies, key=lambda r: r[0])
        self.assertEqual(lost[1]["job"], won[1]["job"])

    def test_a_bad_request_is_refused_for_what_is_wrong_with_it(self):
        self.make_chat("live-a")
        self.hold()
        self.ask()
        self.assertEqual(self.ask("  ")[0], 400)
        self.assertEqual(self.req("POST", "/api/ask", {"doc": "nope", "question": "Q?"})[0], 400)
        self.assertEqual(self.req("POST", "/api/ask", {"doc": "matter:m-000000000000", "question": "Q?"})[0], 404)
        self.assertEqual(self.follow("live-missing")[0], 404)
        self.assertEqual(self.follow("live-a", "  ")[0], 400)
        damaged = server.ChatError(server.HTTPStatus.UNPROCESSABLE_ENTITY, "damaged")
        with mock.patch.object(server, "_matter_doc", side_effect=damaged):
            self.assertEqual(self.req("POST", "/api/ask", {"doc": "matter:m-1", "question": "Q?"})[0], 422)

    def test_the_slot_is_free_after_every_ending(self):
        self.assertEqual(self.finished(self.ask()[1]["job"])["status"], "done")
        self.assertIsNone(server._research_active)
        self.script = Script(fail_on=1)
        self.assertEqual(self.finished(self.ask()[1]["job"])["status"], "error")
        self.assertIsNone(server._research_active)
        script = self.hold()
        job = self.ask()[1]["job"]
        self.cancel(job)
        script.gate.set()
        self.assertEqual(self.finished(job)["status"], "cancelled")
        self.assertIsNone(server._research_active)

    def test_a_new_job_may_start_on_the_cancelled_event(self):
        self.make_chat("live-a")
        for start in (self.ask, lambda: self.follow("live-a", "52.204-21")):
            script = self.hold()
            status, data = start()
            self.assertEqual(status, 202, data)
            self.assertTrue(script.entered.wait(10))
            self.cancel(data["job"])
            script.gate.set()
            for _, ev in self.stream(data["job"]):
                if ev["kind"] == "cancelled":
                    self.script = Script()
                    status, again = start()
                    self.assertEqual(status, 202, again)
                    self.finished(again["job"])
                    break
            else:
                self.fail("no cancelled event")


@unittest.skipUnless(HAVE_FAR, "needs documents/.extracted/far.txt (committed)")
class Lifecycle(ServerCase):
    def test_active_and_snapshot(self):
        script = self.hold()
        job = self.ask()[1]["job"]
        status, data = self.req("GET", "/api/jobs/active")
        self.assertEqual((status, [j["id"] for j in data["jobs"]]), (200, [job]))
        entry = data["jobs"][0]
        self.assertEqual(set(entry), {"id", "kind", "status", "created_at", "meta"})
        self.assertEqual((entry["kind"], entry["status"], entry["meta"]["question"]), ("ask", "running", THIN))
        self.cancel(job)
        self.assertEqual(self.req("GET", "/api/jobs/active")[1]["jobs"][0]["status"], "cancelling")
        script.gate.set()
        self.finished(job)
        self.assertEqual(self.req("GET", "/api/jobs/active")[1], {"jobs": []})

    def test_a_finished_ask_is_found_on_disk_once_forgotten(self):
        job = self.ask()[1]["job"]
        self.finished(job)
        status, live = self.req("GET", f"/api/jobs/{job}")
        self.assertEqual((status, live["status"], live["error"], live["result"]["id"]),
                         (200, "done", None, f"live-{job}"))
        self.assertGreater(live["events_count"], 0)
        server._jobs.pop(job)
        status, disk = self.req("GET", f"/api/jobs/{job}")
        self.assertEqual((status, disk["status"], disk["error"], disk["result"]), (200, "done", None, live["result"]))
        self.assertEqual(disk["meta"], live["meta"])
        self.assertEqual(self.req("GET", "/api/jobs/000000000000")[0], 404)
        self.assertEqual(self.req("GET", "/api/jobs/nope")[0], 404)

    def test_two_pages_follow_one_job_and_one_reconnects(self):
        script = self.hold()
        job = self.ask()[1]["job"]
        got: list[list] = [[], []]
        threads = [threading.Thread(target=lambda out=out: out.extend(self.events(job))) for out in got]
        for t in threads:
            t.start()
        script.gate.set()
        for t in threads:
            t.join(20)
        history = self.finished(job)["history"]
        self.assertGreater(len(history), 2)
        for out in got:
            self.assertEqual(out, list(enumerate(history)))
        self.assertEqual(self.events(job, last=1), list(enumerate(history))[2:])
        self.assertEqual(self.events(job, last=999), [])

    def test_a_stalled_page_holds_nobody_up(self):
        job, record, emit = server._claim_research_slot("ask", {"doc": "far"})
        writing, release = threading.Event(), threading.Event()

        class Stalled:
            def write(self, data):
                writing.set()
                release.wait(20)

            def flush(self):
                pass

        page = types.SimpleNamespace(headers={}, wfile=Stalled(), send_response=lambda *a: None,
                                     send_header=lambda *a: None, end_headers=lambda: None)
        stalled = threading.Thread(target=server.Handler._stream, args=(page, job), daemon=True)
        try:
            emit("log", text="one")
            stalled.start()
            self.assertTrue(writing.wait(5))
            started = time.monotonic()
            emit("log", text="two")
            self.assertLess(time.monotonic() - started, 0.5)
            started = time.monotonic()
            self.assertEqual(self.cancel(job), (202, {"id": job, "status": "cancelling"}))
            self.assertLess(time.monotonic() - started, 0.5)
            got: list = []
            reader = threading.Thread(target=lambda: got.extend(self.events(job)))
            reader.start()
            server._release_research_slot(job)
            emit("cancelled", text="x")
            server._finish_job(record)
            reader.join(10)
            self.assertEqual([e["kind"] for _, e in got], ["log", "log", "cancelled"])
            self.assertFalse(release.is_set())
        finally:
            release.set()
            server._release_research_slot(job)
        stalled.join(5)
        self.assertFalse(stalled.is_alive())

    def test_cancelled_ask_leaves_nothing_behind(self):
        other = self.make_chat("live-other")
        script = self.hold()
        job = self.ask()[1]["job"]
        self.assertTrue(script.entered.wait(10))
        self.assertEqual(len(list(self.runs.glob(f"*/*/live-{job}"))), 1)
        self.assertEqual(self.cancel(job), (202, {"id": job, "status": "cancelling"}))
        script.gate.set()
        self.assertEqual(self.events(job)[-1][1]["kind"], "cancelled")
        self.assertEqual([p.name for p in self.runs.iterdir()], ["20990101T000000Z-chat"])
        self.assertTrue((other / "memo.md").is_file())
        ids = [it["id"] for g in self.req("GET", "/api/runs")[1] for it in g["items"]]
        self.assertEqual(ids, ["live-other"])

    def test_removing_a_folder_keeps_its_siblings(self):
        run = self.runs / "r-chat"
        for name in ("a", "b"):
            (run / "m" / name).mkdir(parents=True)
        server._remove_chat_folder(run / "m" / "a")
        self.assertEqual([p.name for p in (run / "m").iterdir()], ["b"])
        server._remove_chat_folder(run / "m" / "b")
        self.assertFalse(run.exists())
        self.assertTrue(self.runs.exists())

    def test_an_error_keeps_the_trace(self):
        self.script = Script(fail_on=2)
        job = self.ask()[1]["job"]
        last = self.events(job)[-1][1]
        self.assertEqual((last["kind"], last["text"]), ("error", "RuntimeError: the model broke"))
        snap = self.req("GET", f"/api/jobs/{job}")[1]
        self.assertEqual((snap["status"], snap["error"]), ("error", "RuntimeError: the model broke"))
        self.assertEqual(len(list(self.runs.glob(f"*/*/live-{job}/trace.jsonl"))), 1)
        self.assertEqual(self.req("GET", "/api/runs")[1], [])

    def test_cancelled_follow_up_changes_no_file(self):
        folder = self.make_chat("live-a")
        before = {n: (folder / n).read_bytes() for n in CHAT_FILES}
        script = self.hold()
        job = self.follow("live-a", "52.204-21")[1]["job"]
        self.assertTrue(script.entered.wait(10))
        self.assertEqual(self.cancel(job)[0], 202)
        script.gate.set()
        self.assertEqual(self.events(job)[-1][1]["kind"], "cancelled")
        self.assertEqual((server._chat_active, server._research_active), ({}, None))
        self.assertEqual({n: (folder / n).read_bytes() for n in CHAT_FILES}, before)

    def test_a_cancel_after_the_commit_point_comes_too_late(self):
        saving, resume, real = threading.Event(), threading.Event(), chat.save_state

        def slow(folder, st):
            saving.set()
            resume.wait(20)
            real(folder, st)

        with mock.patch.object(chat, "save_state", slow):
            job = self.ask()[1]["job"]
            try:
                self.assertTrue(saving.wait(10))
                self.assertEqual(self.cancel(job), (202, {"id": job, "status": "cancelling"}))
                self.assertEqual(self.cancel(job), (202, {"id": job, "status": "cancelling"}))
            finally:
                resume.set()
            self.assertEqual(self.events(job)[-1][1]["kind"], "done")
        self.assertEqual(len(list(self.runs.glob(f"*/*/live-{job}/memo.md"))), 1)
        self.assertEqual(self.cancel(job), (200, {"id": job, "status": "done"}))
        self.assertEqual(self.req("GET", f"/api/jobs/{job}")[1]["status"], "done")


class JobRules(ServerCase):
    def test_what_can_be_cancelled(self):
        self.assertEqual(self.cancel("000000000000")[0], 404)
        for kind in ("pull", "map", "send", "ocr"):
            job, record, _ = server._new_job(kind)
            server._register_job(record)
            self.assertEqual(self.cancel(job)[0], 409, kind)
            self.assertFalse(record["cancel_token"].is_cancelled())
            server._finish_job(record)
        for status in server.TERMINAL_STATUSES:
            job, record, emit = server._new_job("ask")
            server._register_job(record)
            emit(status)
            server._finish_job(record)
            self.assertEqual(self.cancel(job), (200, {"id": job, "status": status}))

    def test_finished_jobs_are_forgotten_and_running_ones_kept(self):
        with mock.patch.object(server, "_jobs", {}), mock.patch.object(server, "MAX_FINISHED_JOBS", 2):
            running = server._new_job("ask")[1]
            running["created_at"] = 0
            server._register_job(running)
            done = [server._new_job()[1] for _ in range(4)]
            for n, j in enumerate(done):
                server._register_job(j)
                server._finish_job(j)
                j["finished_at"] = time.time() - 10 + n
            server._register_job(server._new_job()[1])
            self.assertIn(running["id"], server._jobs)
            self.assertEqual([j["id"] in server._jobs for j in done], [False, False, True, True])
            done[2]["finished_at"] = time.time() - server.JOB_TTL_SECONDS - 1
            server._register_job(server._new_job()[1])
            self.assertEqual([j["id"] in server._jobs for j in done], [False, False, False, True])

    def test_only_this_computers_own_pages(self):
        for method, path in (("GET", "/api/jobs/active"), ("GET", "/api/jobs/000000000000"),
                             ("POST", "/api/jobs/000000000000/cancel")):
            for headers in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}):
                self.assertEqual(self.req(method, path, headers=headers)[0], 403, (path, headers))
        self.assertEqual(self.req("GET", "/api/demo/jobs/active")[0], 404)
        self.assertEqual(self.req("POST", "/api/demo/jobs/000000000000/cancel")[0], 404)


class MapJobs(tma.Store):
    def test_a_refused_map_leaves_no_job(self):
        before = set(server._jobs)
        with self.assertRaises(matters.MatterError):
            server.start_map_job("m-000000000000")
        self.assertEqual(set(server._jobs), before)

    def test_a_prepared_review_counts_as_done(self):
        mid = self.matter([("msa.txt", tma.CONTRACT)], mapped=False)
        with mock.patch.object(server, "NAMES_MODEL_FACTORY", lambda: tma.FakeNames(tma.NAMES)):
            job = server._jobs[server.start_map_job(mid)]
            wait_for(lambda: job["done"], "the review")
        self.assertEqual((job["status"], job["history"][-1]["kind"]), ("done", "review_ready"))


if __name__ == "__main__":
    unittest.main()
