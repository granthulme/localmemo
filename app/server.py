"""LocalMemo: local web app.

Runs on this machine only (127.0.0.1). Standard library only, so it can later be packaged as a desktop
program without a dependency tree.

- Chat: ask a question about a document; the local model builds a research memo, then answers follow-ups
  (fetching named provisions or quoted terms, or researching a new question). Nothing is sent anywhere.
  Chats are saved in runs/<stamp>-chat/ and listed with past research.
- Past research also lists earlier evaluation runs (runs/*-memo-dialogue), whose recorded AI-reader rounds
  are shown read-only. The code that ran those readers is not part of this repository.
- Client matters: the only path that calls a cloud model (Savant maps the redacted files, after review).

Start:  .venv/bin/python app/server.py [--port 8765]
Settings such as SUBQ_API_KEY and LOCALMEMO_MODEL are read from .env (see install.py).
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
_APP = Path(__file__).resolve().parent
STATIC = _APP / "web" / "dist"     # the built React app (committed)
RUNS = ROOT / "runs"
DEMO = ROOT / "demo"   # committed, read-only worked examples (scripts/build_demo_bundle.py)
sys.path.insert(0, str(ROOT / "harness"))

import config  # noqa: E402

config.load_env()     # before the other harness modules read os.environ

import build_map as bm  # noqa: E402
import chat  # noqa: E402
import explorer  # noqa: E402
import export_memo  # noqa: E402
import hardware  # noqa: E402
import matters  # noqa: E402
import memo_pipeline as mp  # noqa: E402
import ocr  # noqa: E402
import run_branches as rb  # noqa: E402
import run_local as rl  # noqa: E402
import search_runs  # noqa: E402
import settings_store  # noqa: E402
import usage_ledger  # noqa: E402

# Dictation is optional: a broken or missing import never stops the server.
sys.path.insert(0, str(_APP))
try:
    import dictation  # noqa: E402
except Exception:  # noqa: BLE001
    dictation = None
DICTATION = None  # a dictation.DictationService, created and started in main()
MAX_AUDIO_BYTES = 15 * 1024 * 1024
MAX_JSON_BYTES = 256 * 1024
MAX_SEARCH_CHARS = 200
# Map jobs: the Savant client and the local name model are made by these (tests replace them).
SAVANT_CLIENT_FACTORY = None
NAMES_MODEL_FACTORY = None

DOC_IDS = ("caa2021", "corporations_act", "far")
QUESTION_FILES = ("local_questions.json", "fresh_questions.json")
# Recorded evaluation runs (runs/*-memo-dialogue and demo/) may hold these readers' rounds. They are only
# read and shown; a new question never goes to a reader.
RECORDED_READERS = ("sonnet", "savant", "opus")
PULL_MODELS = ("qwen3.5:4b", "qwen3.5:9b")
_SAFE = re.compile(r"^[A-Za-z0-9._:\-]+$")

_docs: dict[str, rb.Doc] = {}
_docs_lock = threading.Lock()
_matter_docs: "OrderedDict[str, tuple[str, rb.Doc]]" = OrderedDict()   # mid -> (map_hash, doc), LRU
MATTER_DOC_CACHE_CAP = 4
_meta_cache: dict[tuple[str, str, str], object] = {}   # (scope, doc_id, field) -> value


class SourceUnavailable(Exception):
    """The source text cannot be served (the extracted document is not on this machine)."""


def runs_root(scope: str = "workspace") -> Path:
    return DEMO / "runs" if scope == "demo" else RUNS


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _doc_field(doc_id: str, field: str, scope: str = "workspace"):
    """A document's "title" or text length ("chars"), without needing documents/.extracted (git-ignored).
    Each map file is parsed at most once per process, and the large index only when the length is asked for."""
    key = (scope, doc_id, field)
    with _docs_lock:
        if key in _meta_cache:
            return _meta_cache[key]
    if scope == "demo":
        value = _read_json(DEMO / "docs.json")[doc_id][field]
    elif field == "title":
        value = _read_json(rb.bi.MAPS_DIR / f"{doc_id}.json").get("title", doc_id)
    else:
        nodes = _read_json(rb.bi.MAPS_DIR / f"{doc_id}.index-thes.json")["nodes"]
        value = max(n["chars"][1] for n in nodes) - 1     # the index ends one past the text length
    with _docs_lock:
        _meta_cache[key] = value
    return value


def load_manifest() -> list[dict]:
    p = DEMO / "manifest.json"
    return _read_json(p).get("items", []) if p.is_file() else []


def demo_available() -> bool:
    try:
        return (DEMO / "sources.json").is_file() and (DEMO / "docs.json").is_file() and bool(list_runs("demo"))
    except (OSError, ValueError, KeyError):
        return False


# Port of normalizeRefKey in app/web/src/lib/citations.tsx: keep the two in step.
_REF_KEY = re.compile(r"^(D\d+:(?:Schedule|Annexure|Appendix) [A-Z0-9]+|D\d+(?::§?\d+(?:\.\d+)*[A-Za-z]?)?(?=$|[\s(,;\]])|[A-Z]{1,3}:L?\d+[A-Za-z0-9.\-]*?|s{1,2} \d+[A-Z]{0,4}|\d{1,2}\.\d{3,4}(?:-\d+)?)(?=$|[\s(,;])")


def normalize_ref_key(inner: str) -> str:
    m = _REF_KEY.match(inner)
    return re.sub(r"^ss ", "s ", m.group(1)) if m else inner


_jobs: dict[str, dict] = {}
# Lock order: _chat_lock, then _jobs_lock. Never take either while holding a job's "cond".
_jobs_lock = threading.Lock()
TERMINAL_STATUSES = ("done", "error", "cancelled")
RESEARCH_KINDS = ("ask", "followup")       # the jobs that share the one research slot and can be cancelled
JOB_TTL_SECONDS = 3600
MAX_FINISHED_JOBS = 100


MATTER_PREFIX = "matter:"


def is_doc_handle(handle) -> bool:
    return isinstance(handle, str) and (handle in DOC_IDS or handle.startswith(MATTER_PREFIX))


def _matter_doc(handle: str) -> rb.Doc:
    """A mapped client matter as a document, or ChatError with the status the plan's table gives."""
    mid = handle[len(MATTER_PREFIX):]
    if not matters.MATTER_ID.match(mid):
        raise ChatError(HTTPStatus.BAD_REQUEST, "malformed document handle")
    try:
        with matters.lock(mid):
            m = matters.get(mid)
            ok, reason, status = matters.askable(m)
    except matters.MatterError:
        raise ChatError(HTTPStatus.NOT_FOUND, "Matter not found (it may have been deleted).") from None
    if not ok:
        raise ChatError(HTTPStatus(status), reason, mapStatus=m.get("map_status"))
    h = m.get("map_hash")
    with _docs_lock:
        hit = _matter_docs.get(mid)
        if hit is not None and hit[0] == h:
            _matter_docs.move_to_end(mid)
            return hit[1]
    try:
        with matters.lock(mid):
            matters.refresh_index(matters.MATTERS_DIR / mid, mid)
            doc = rb.Doc.from_matter(matters.MATTERS_DIR / mid, m.get("name") or "Client matter", map_hash=h)
    except rb.MatterCorrupt:
        raise ChatError(HTTPStatus.UNPROCESSABLE_ENTITY, "Matter files are damaged: map again.") from None
    doc.by_key = {}
    for j, n in enumerate(doc.nodes):
        doc.by_key.setdefault(n["key"].split("~")[0], j)
    doc.handle = handle
    with _docs_lock:
        _matter_docs[mid] = (h, doc)
        _matter_docs.move_to_end(mid)
        while len(_matter_docs) > MATTER_DOC_CACHE_CAP:
            _matter_docs.popitem(last=False)
    return doc


def forget_matter_doc(mid: str) -> None:
    with _docs_lock:
        _matter_docs.pop(mid, None)


def matter_snapshot(handle: str) -> dict:
    """What a chat keeps about its matter, so it stays displayable after the matter is deleted."""
    m = matters.get(handle[len(MATTER_PREFIX):])
    return {"matter_title": m.get("name"), "matter_chars": sum(f.get("chars", 0) for f in m.get("files", [])),
            "matter_outbound_chars": m.get("outbound_chars"), "matter_mapped_at": m.get("mapped_at")}


def get_doc(doc_id: str) -> rb.Doc:
    if isinstance(doc_id, str) and doc_id.startswith(MATTER_PREFIX):
        return _matter_doc(doc_id)
    if doc_id not in DOC_IDS:
        raise ChatError(HTTPStatus.BAD_REQUEST, "choose a document")
    with _docs_lock:
        if doc_id not in _docs:
            doc = rb.Doc(doc_id, "thes")
            doc.by_key = {}
            for j, n in enumerate(doc.nodes):
                doc.by_key.setdefault(n["key"].split("~")[0], j)
            _docs[doc_id] = doc
        return _docs[doc_id]


def all_questions() -> dict[str, dict]:
    out = {}
    for name in QUESTION_FILES:
        p = ROOT / "eval" / name
        if p.exists():
            for q in json.loads(p.read_text(encoding="utf-8"))["questions"]:
                out[q["id"]] = {"id": q["id"], "doc": q["doc"], "question": q["question"],
                                "set": "fresh" if name.startswith("fresh") else "original"}
    return out


def _is_chat(run: str) -> bool:
    return run.endswith("-chat")


def list_runs(scope: str = "workspace") -> list[dict]:
    """Every chat and recorded evaluation run with its question folders, newest first.
    In the demo scope: the demo bundle only, in manifest order, each item with its title and summary."""
    root = runs_root(scope)
    questions = all_questions()
    folders = list(root.glob("*-memo-dialogue")) + ([] if scope == "demo" else list(root.glob("*-chat")))
    runs = []
    for run in sorted(folders, key=lambda r: r.name, reverse=True):
        items = []
        for memo in sorted(run.glob("*/*/memo.md")):
            qid, model = memo.parent.name, memo.parent.parent.name
            readers = [r for r in RECORDED_READERS if (memo.parent / f"{r}.md").exists()]
            q = questions.get(qid) or _live_question(memo.parent)
            if not q or (not readers and not _is_chat(run.name)):
                continue
            items.append({"run": run.name, "model": model, "id": qid, "doc": q["doc"],
                          "question": q["question"], "set": q.get("set", "live"), "readers": readers,
                          **({"title": q["title"]} if q.get("title") else {})})
        if items:
            runs.append({"run": run.name, "items": items})
    # One entry per memo: a later evaluation run that re-read the same memo adds its readers to the run
    # that built it. Chats are never merged.
    seen: dict[tuple, dict] = {}
    for run in reversed(runs):
        if _is_chat(run["run"]):
            continue
        keep = []
        for it in run["items"]:
            k = (it["id"], it["model"], _memo_hash(root / it["run"] / it["model"] / it["id"]))
            if k in seen:
                seen[k]["readers"] = list(dict.fromkeys(seen[k]["readers"] + it["readers"]))
            else:
                seen[k] = it
                keep.append(it)
        run["items"] = keep
    runs = [r for r in runs if r["items"]]
    if scope == "demo":
        order = {(m["run"], m["model"], m["id"]): i for i, m in enumerate(load_manifest())}
        meta = {(m["run"], m["model"], m["id"]): m for m in load_manifest()}
        for r in runs:
            for it in r["items"]:
                m = meta.get((it["run"], it["model"], it["id"]), {})
                it["title"], it["summary"] = m.get("title", it["id"]), m.get("summary", "")
            r["items"].sort(key=lambda it: order.get((it["run"], it["model"], it["id"]), 99))
        runs.sort(key=lambda r: min(order.get((it["run"], it["model"], it["id"]), 99) for it in r["items"]))
    return runs


def _memo_hash(folder: Path) -> str:
    import hashlib
    return hashlib.sha1((folder / "memo.md").read_bytes()).hexdigest()


def sibling_folders(run: str, model: str, qid: str, scope: str = "workspace") -> list[Path]:
    """This run's folder, then other runs' folders holding the same memo for the same question."""
    root = runs_root(scope)
    first = root / run / model / qid
    h = _memo_hash(first)
    out = [first]
    for other in sorted(root.glob(f"*-memo-dialogue/{model}/{qid}/memo.md")):
        if other.parent != first and _memo_hash(other.parent) == h:
            out.append(other.parent)
    return out


def _live_question(folder: Path) -> dict | None:
    p = folder / "question.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def load_results(run: str, scope: str = "workspace") -> dict[tuple[str, str], dict]:
    out = {}
    p = runs_root(scope) / run / "results.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                out[(r["model"].replace(":", "_").replace("/", "_"), r["id"])] = r
    return out


def item_detail(run: str, model: str, qid: str, scope: str = "workspace") -> dict:
    detail = _item_detail(run, model, qid, scope)
    if scope != "demo":
        detail["export_footer"] = export_memo.build_footer(detail)
    return detail


def _item_detail(run: str, model: str, qid: str, scope: str) -> dict:
    folder = runs_root(scope) / run / model / qid
    if not (folder / "memo.md").exists():
        raise KeyError(qid)
    q = all_questions().get(qid) or _live_question(folder) or {}
    known = q.get("doc") in DOC_IDS
    base = {"run": run, "model": model, "id": qid, "question": q.get("question", ""), "doc": q.get("doc"),
            "doc_title": _doc_field(q["doc"], "title", scope) if known else q.get("doc"),
            "doc_chars": _doc_field(q["doc"], "chars", scope) if known else None,
            "created": q.get("created"), **({"title": q["title"]} if q.get("title") else {})}
    if scope != "demo" and isinstance(q.get("doc"), str) and q["doc"].startswith(MATTER_PREFIX):
        base.update(_matter_detail(q))
    if scope != "demo" and _is_chat(run) and (folder / "state.json").exists():
        st = chat.load_state(folder)
        first = st["sections"][0].get("build", {}) if st.get("sections") else {}
        with _chat_lock:
            active = _chat_active.get(str(folder.resolve()))
        return {**base, "kind": "chat", "memo": chat.first_memo(folder, st),
                "memo_full": (folder / "memo.md").read_text(encoding="utf-8"),
                "build": {k: first.get(k) for k in ("listing", "seconds", "calls", "sections_read", "timed_out")
                          if k in first},
                "units": chat.units(st), "readers": {}, "followups": chat.read_followups(folder),
                "active_job": active, "sent_total": 0,
                "followup_hint": chat.FOLLOWUP_HINT}
    memo = (folder / "memo.md").read_text(encoding="utf-8")
    result = load_results(run, scope).get((model, qid), {})
    build = result.get("build", {})
    readers = {}
    for r in RECORDED_READERS:
        for f in sibling_folders(run, model, qid, scope):
            if (f / f"{r}.md").exists():
                break
        else:
            continue
        p = f / f"{r}.md"
        rounds = (load_results(f.parent.parent.name, scope).get((model, qid)) or {}).get(r) or []
        readers[r] = {"markdown": p.read_text(encoding="utf-8"),
                      "rounds": [{"round": x.get("round"), "prompt_chars": x.get("prompt_chars"),
                                  "requests": x.get("requests") or [],
                                  "resolved": x.get("resolved") or [],
                                  "reply": x.get("reply", "")} for x in rounds]}
    sent = sum(int(x.get("prompt_chars") or 0) for rd in readers.values() for x in rd["rounds"])
    return {**base, "kind": "evaluation", "memo": memo, "memo_full": memo,
            "build": {k: build.get(k) for k in ("listing", "seconds", "calls", "sections_read", "timed_out")
                      if k in build},
            "units": _count_forms(folder), "readers": readers, "followups": [], "active_job": None,
            "sent_total": sent}


def _matter_detail(q: dict) -> dict:
    """Title, size and what left the computer for a chat over a client matter: from the live matter,
    else from the snapshot the chat kept when it started. Never fails for a deleted matter."""
    live = None
    mid = q["doc"][len(MATTER_PREFIX):]
    if matters.MATTER_ID.match(mid):
        try:
            live = matter_snapshot(q["doc"])
        except matters.MatterError:
            live = None
    def pick(k):
        v = (live or {}).get(k)
        return v if v is not None else q.get(k)
    return {"doc_title": pick("matter_title") or "Client matter", "doc_chars": pick("matter_chars"),
            "egress": {"kind": "matter", "outbound_chars": pick("matter_outbound_chars"),
                       "mapped_at": pick("matter_mapped_at")},
            # The map the first memo's line numbers belong to, not the matter's present one.
            **({"map_hash": q["map_hash"]} if q.get("map_hash") else {})}


def _count_forms(folder: Path) -> dict:
    p = folder / "forms.json"
    if not p.exists():
        return {}
    forms = json.loads(p.read_text(encoding="utf-8")).get("forms", [])
    return {"units": len(forms), "relevant": sum(1 for f in forms if f.get("relevant")),
            "sections": len({f.get("node") for f in forms})}


def demo_source(doc_id: str, key: str) -> dict:
    """A pre-extracted provision from demo/sources.json. Never touches documents/."""
    if doc_id not in DOC_IDS:
        raise KeyError(doc_id)
    sources = _read_json(DEMO / "sources.json")
    return sources[doc_id][normalize_ref_key(key.split("~")[0])]


def _section(doc_id: str, key: str) -> tuple[rb.Doc, int]:
    """The document and the section a citation's key names. KeyError when it names none."""
    try:
        doc = get_doc(doc_id)
    except FileNotFoundError:
        raise SourceUnavailable("source text not extracted; see README setup") from None
    j = doc.by_key.get(key.split("~")[0])
    if j is None:
        hits = mp.references_in(doc, key, None)
        if not hits:
            raise KeyError(key)
        j = hits[0]
    return doc, j


WINDOW, MAX_WINDOW, LINES_BEFORE = 400, 1000, 40


def document(doc_id: str, key: str, start: int | None = None, count: int = WINDOW) -> dict:
    """Lines of the file a section is in, as stored, numbered from 1 in that file (memo_pipeline.lines_of).
    Never a line of another file in the matter."""
    doc, j = _section(doc_id, key)
    first, last = doc.files[doc.file_of(j)]
    total = last - first + 1
    section = mp.lines_of(doc, j) or (1, 1)
    count = min(count, MAX_WINDOW)
    a = max(1, min(section[0] - LINES_BEFORE if start is None else start, total - count + 1))
    b = min(total, a + count - 1)
    d = doc.file_of(j)
    return {"key": doc.nodes[j]["key"].split("~")[0], "title": doc.file_names.get(d) or doc.title,
            "section_label": mp.section_label(doc, j), "first": a, "last": b, "total": total, "section": list(section),
            "map_hash": doc.map_hash, "lines": [doc.line(first + n - 1) for n in range(a, b + 1)]}


def source(doc_id: str, key: str) -> dict:
    doc, j = _section(doc_id, key)
    text = rb.clean_law(mp.whole_text(doc, j))
    return {"key": doc.nodes[j]["key"].split("~")[0], "label": doc.nodes[j].get("label", ""),
            "where": doc.where(j), "text": text[:60000], "truncated": len(text) > 60000}


# ---------------------------------------------------------------- live jobs

def _local_model(model_name: str) -> rb.Model:
    return rb.Model(model_name, config.ollama_host(), config.context_window(), show_fn=rl.ollama_show)


def _model_folder(model_name: str) -> str:
    return model_name.replace(":", "_").replace("/", "_")


_chat_active: dict[str, str] = {}      # chat folder -> running follow-up job id
_research_active: str | None = None    # the one ask or follow-up running
_chat_lock = threading.Lock()          # guards both


def _claim_research_slot(kind: str, meta: dict, chat_key: str | None = None,
                         state_file: Path | None = None) -> tuple[str, dict, callable]:
    """Create and register a research job, or raise 409 naming the one already running."""
    global _research_active
    with _chat_lock:
        busy_id = _research_active or (_chat_active.get(chat_key) if chat_key else None)
        if busy_id:
            with _jobs_lock:
                busy = _jobs.get(busy_id)
            raise ChatError(HTTPStatus.CONFLICT, "research is already running", job=busy_id,
                            kind=busy["kind"] if busy else None, meta=busy["meta"] if busy else {})
        if state_file is not None and not state_file.is_file():   # deleted since it was checked above
            raise ChatError(HTTPStatus.NOT_FOUND, "chat not found")
        job_id, job, emit = _new_job(kind, meta)
        _register_job(job)
        _research_active = job_id
        if chat_key is not None:
            _chat_active[chat_key] = job_id
    return job_id, job, emit


def _release_research_slot(job_id: str, chat_key: str | None = None) -> None:
    """Safe to call twice. Workers call it before their last event, so whoever sees that event can start
    the next job at once."""
    global _research_active
    with _chat_lock:
        if _research_active == job_id:
            _research_active = None
        if chat_key is not None and _chat_active.get(chat_key) == job_id:
            del _chat_active[chat_key]


def _remove_chat_folder(folder: Path) -> None:
    """Remove a cancelled chat's unfinished folder, and its <model> and <run> folders if now empty."""
    shutil.rmtree(folder, ignore_errors=True)
    for parent in (folder.parent, folder.parent.parent):
        try:
            parent.rmdir()
        except OSError:                # holds something else
            return


def start_job(doc_id: str, question: str, model_name: str, doc: rb.Doc | None = None) -> str:
    """A new chat: the local model builds the first memo. Nothing leaves this computer.
    Every refusal is raised before the job exists."""
    is_matter = doc_id.startswith(MATTER_PREFIX)
    if doc is None:
        if is_matter:
            doc = get_doc(doc_id)
        elif doc_id not in DOC_IDS:
            raise ChatError(HTTPStatus.BAD_REQUEST, "choose a document")
    extra = matter_snapshot(doc_id) if is_matter else None
    doc_title = (extra.get("matter_title") or "Client matter") if is_matter else _doc_field(doc_id, "title")
    job_id, job, emit = _claim_research_slot(
        "ask", {"doc": doc_id, "doc_title": doc_title, "question": question, "model": model_name})

    def work():
        folder: Path | None = None
        try:
            d = doc or get_doc(doc_id)
            job["cancel_token"].check()
            run = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-chat"
            qid = f"live-{job_id}"
            folder = RUNS / run / _model_folder(model_name) / qid
            folder.mkdir(parents=True, exist_ok=True)
            model = _local_model(model_name)
            model.trace_path = folder / "trace.jsonl"
            model.cancel_token = job["cancel_token"]
            emit("stage", stage="build", text=f"Local model {model_name} is sorting your question, then researching {d.title}")
            memo = chat.start(model, d, doc_id, question, folder, qid, model_name,
                              log=lambda t: emit("log", text=t), extra=extra)
            emit("stage", stage="memo", text=f"Memo ready: {len(memo):,} characters, {model.calls} local model "
                                             "calls. Nothing left this computer.")
            _release_research_slot(job_id)
            emit("done", run=run, model=folder.parent.name, id=qid)
        except rl.CancelledError:
            if folder is not None and folder.exists():
                _remove_chat_folder(folder)
            _release_research_slot(job_id)
            emit("cancelled", text="Research cancelled.")
        except Exception as e:  # report every failure to the page; the folder keeps its trace
            _release_research_slot(job_id)
            emit("error", text=f"{type(e).__name__}: {e}")
        finally:
            _release_research_slot(job_id)
            _finish_job(job)

    threading.Thread(target=work, daemon=True).start()
    return job_id


class ChatError(Exception):
    def __init__(self, status: HTTPStatus, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def item_folder(run: str, model: str, qid: str, scope: str = "workspace") -> Path:
    """The folder an item's address names, always inside its runs folder. It may not exist."""
    if not all(_SAFE.fullmatch(x) and x not in (".", "..") for x in (run, model, qid)):
        raise ChatError(HTTPStatus.BAD_REQUEST, "bad path")
    folder = (runs_root(scope) / run / model / qid).resolve()
    if runs_root(scope).resolve() not in folder.parents:
        raise ChatError(HTTPStatus.BAD_REQUEST, "bad path")
    return folder


def chat_folder(run: str, model: str, qid: str) -> Path:
    """The folder of a chat that may take follow-ups, be renamed or be deleted. Demo items and recorded
    evaluation runs are read-only (403)."""
    folder = item_folder(run, model, qid)
    if not _is_chat(run):
        raise ChatError(HTTPStatus.FORBIDDEN, "only your own chats can be changed")
    if not (folder / "state.json").is_file():
        raise ChatError(HTTPStatus.NOT_FOUND, "chat not found")
    return folder


def start_followup(run: str, model_folder: str, qid: str, message: str) -> str:
    folder = chat_folder(run, model_folder, qid)
    message = message.strip()
    if not message:
        raise ChatError(HTTPStatus.BAD_REQUEST, "write a follow-up first")
    q = _live_question(folder) or {}
    doc_id = q.get("doc")
    if not is_doc_handle(doc_id):
        raise ChatError(HTTPStatus.BAD_REQUEST, "this chat's document is not available")
    # A matter's refusals (deleted, stale, damaged) come back before any job exists.
    is_matter = doc_id.startswith(MATTER_PREFIX)
    doc = get_doc(doc_id) if is_matter else None
    doc_title = _matter_detail(q)["doc_title"] if is_matter else _doc_field(doc_id, "title")
    key = str(folder)
    job_id, job, emit = _claim_research_slot(
        "followup", {"run": run, "model": model_folder, "id": qid, "doc": doc_id, "doc_title": doc_title,
                     "message": message}, chat_key=key, state_file=folder / "state.json")

    def work():
        try:
            model_name = q.get("model") or config.local_model()
            model = _local_model(model_name)
            model.trace_path = folder / "trace.jsonl"
            model.cancel_token = job["cancel_token"]
            d = doc or get_doc(doc_id)
            kind = "documents" if chat.documents_asked(d, message) is not None else chat.classify(d, message)[0]
            emit("stage", stage="followup", route=kind,
                 text=("Fetching the provisions you named" if kind == "fetch"
                       else "Checking the matter's documents" if kind == "documents"
                       else f"Local model {model_name} is sorting your follow-up, then researching it"))
            entry = chat.followup(model, d, folder, message, log=lambda t: emit("log", text=t))
            emit("followup", entry=entry)
            _release_research_slot(job_id, key)
            emit("done", run=run, model=model_folder, id=qid)
        except rl.CancelledError:          # raised before chat.followup changes any of the chat's files
            _release_research_slot(job_id, key)
            emit("cancelled", text="Follow-up cancelled.")
        except Exception as e:  # noqa: BLE001
            _release_research_slot(job_id, key)
            emit("error", text=f"{type(e).__name__}: {e}")
        finally:
            _release_research_slot(job_id, key)
            _finish_job(job)

    threading.Thread(target=work, daemon=True).start()
    return job_id


def rename_chat(run: str, model: str, qid: str, title: str) -> str | None:
    folder = chat_folder(run, model, qid)
    with _chat_lock:
        if not (folder / "state.json").is_file():
            raise ChatError(HTTPStatus.NOT_FOUND, "chat not found")
        try:
            stored = chat.rename(folder, title)
        except ValueError as e:
            raise ChatError(HTTPStatus.BAD_REQUEST, str(e)) from None
        search_runs.invalidate(folder)
    return stored


def delete_chat(run: str, model: str, qid: str) -> None:
    with _chat_lock:
        folder = chat_folder(run, model, qid)
        if str(folder) in _chat_active:
            raise ChatError(HTTPStatus.CONFLICT, "Cannot delete a chat while a follow-up is running.")
        try:
            chat.delete(folder, RUNS)
        except chat.DeleteIncompleteError as e:
            raise ChatError(HTTPStatus.INTERNAL_SERVER_ERROR, str(e), removedFromList=True) from None
        except OSError:                         # it could not be taken off the list: nothing was deleted
            raise ChatError(HTTPStatus.INTERNAL_SERVER_ERROR, "The chat could not be deleted. Try again.") from None
        finally:
            search_runs.invalidate(folder)


def _live_doc_title(doc: str) -> str | None:
    """A document's present name; None when its matter is gone."""
    try:
        if doc.startswith(MATTER_PREFIX):
            mid = doc[len(MATTER_PREFIX):]
            return matters.get(mid).get("name") if matters.MATTER_ID.match(mid) else None
        return _doc_field(doc, "title") if doc in DOC_IDS else None
    except (matters.MatterError, OSError, ValueError):
        return None


def search_memos(query: str) -> dict:
    """Saved memos matching a title, question, matter, phrase or cited provision. Local files only."""
    if len(query) > MAX_SEARCH_CHARS:
        raise ChatError(HTTPStatus.BAD_REQUEST, f"the search is too long (at most {MAX_SEARCH_CHARS} characters)")
    q = " ".join(query.split())
    items = [it for r in list_runs() for it in r["items"]] if q else []
    return {"query": q, "results": search_runs.search(items, RUNS, q, _live_doc_title)}


_pull = {"job": None}
_pull_lock = threading.Lock()
PULL_READ_TIMEOUT = 120      # seconds without a progress line before a pull is given up


def start_pull(model_name: str, opener=None) -> str:
    """Download a local model through Ollama's /api/pull, with progress on the job's events."""
    import urllib.request
    if model_name not in PULL_MODELS:
        raise ChatError(HTTPStatus.BAD_REQUEST, "unknown model")
    with _pull_lock:
        if _pull["job"]:
            raise ChatError(HTTPStatus.CONFLICT, "a download is already running", job=_pull["job"])
        job_id, job, emit = _new_job("pull", {"model": model_name})
        _register_job(job)
        _pull["job"] = job_id
    opener = opener or urllib.request.urlopen

    def work():
        try:
            req = urllib.request.Request(f"{config.ollama_host()}/api/pull",
                                         json.dumps({"model": model_name, "stream": True}).encode(),
                                         {"Content-Type": "application/json"})
            emit("stage", stage="pull", text=f"Downloading {model_name}")
            last = 0.0
            with opener(req, timeout=PULL_READ_TIMEOUT) as r:
                for raw in r:
                    if not raw.strip():
                        continue
                    msg = json.loads(raw)
                    if msg.get("error"):
                        raise RuntimeError(msg["error"])
                    total, done = msg.get("total"), msg.get("completed")
                    now = time.monotonic()
                    if now - last > 0.5 or msg.get("status") == "success":
                        last = now
                        emit("progress", status=msg.get("status", ""), total=total, completed=done)
                    if msg.get("status") == "success":
                        break
                else:
                    raise RuntimeError("the download ended before it finished")
            emit("done", model=model_name)
        except Exception as e:  # noqa: BLE001
            emit("error", text=f"{type(e).__name__}: {e}")
        finally:
            with _pull_lock:
                _pull["job"] = None
            _finish_job(job)

    threading.Thread(target=work, daemon=True).start()
    return job_id


_ocr_install = {"job": None}
_ocr_install_lock = threading.Lock()
OCR_REQUIREMENTS = ROOT / "requirements-ocr.txt"
OCR_CHECK_SCRIPT = ROOT / "scripts" / "check_ocr.py"
OCR_PIP = None          # tests: callable(argv, on_line) -> exit code, in place of running pip


def _run_pip(argv: list[str], on_line) -> int:
    if OCR_PIP is not None:
        return OCR_PIP(argv, on_line)
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    for line in proc.stdout:
        on_line(line.rstrip())
    return proc.wait()


def _ocr_selftest_in_process() -> bool:
    try:
        importlib.invalidate_caches()
        if not ocr.status()["available"]:
            return False
        return ocr.selftest()[0]
    except Exception:  # noqa: BLE001 - e.g. a package that only imports in a fresh process
        return False


def _ocr_selftest_subprocess() -> bool:
    try:
        r = subprocess.run([sys.executable, str(OCR_CHECK_SCRIPT), "--selftest"], capture_output=True,
                           timeout=600, check=False)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def start_ocr_install() -> str:
    """Install the OCR extra into this server's own .venv from the fixed, pinned requirements-ocr.txt
    (ready-made builds only), then check it reads the bundled test image. Takes nothing from the client."""
    st = ocr.status()
    if not st["platform_supported"]:
        raise ChatError(HTTPStatus.BAD_REQUEST, f"OCR is not available on this kind of computer ({st['reason']}).")
    with _ocr_install_lock:
        if _ocr_install["job"]:
            raise ChatError(HTTPStatus.CONFLICT, "OCR is already being installed", job=_ocr_install["job"])
        job_id, job, emit = _new_job("ocr")
        _register_job(job)
        _ocr_install["job"] = job_id

    def work():
        try:
            emit("stage", stage="install", text="Installing the OCR packages (about 400 MB)")
            tail: list[str] = []
            last = [0.0]

            def on_line(line: str):
                if not line.strip():
                    return
                tail.append(line)
                del tail[:-15]
                now = time.monotonic()
                if now - last[0] > 0.3:
                    last[0] = now
                    emit("progress", status=line[:200])

            code = _run_pip([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                             "--only-binary=:all:", "-r", str(OCR_REQUIREMENTS)], on_line)
            if code != 0:
                emit("error", text="The OCR packages could not be installed:\n" + "\n".join(tail[-8:]))
                return
            emit("stage", stage="selftest", text="Checking OCR on a test image")
            if _ocr_selftest_in_process():
                emit("done", restartRequired=False, text="OCR is on. Add the files again that needed OCR.")
            elif _ocr_selftest_subprocess():
                emit("done", restartRequired=True,
                     text="OCR is installed. Restart LocalMemo to finish turning it on.")
            else:
                emit("error", text="OCR was installed but could not read the test image. Try again, or run "
                                   "install.py.")
        except Exception as e:  # noqa: BLE001
            emit("error", text=f"{type(e).__name__}: {e}")
        finally:
            with _ocr_install_lock:
                _ocr_install["job"] = None
            _finish_job(job)

    threading.Thread(target=work, daemon=True).start()
    return job_id


def ocr_setup_status() -> dict:
    return {**ocr.status(), "active_job": _ocr_install["job"]}


def _new_job(kind: str = "other", meta: dict | None = None) -> tuple[str, dict, callable]:
    """A job in memory only: _register_job() makes it visible, once nothing can refuse it any more.
    job["cond"] guards the job's fields and wakes every page that follows its events."""
    job_id = uuid.uuid4().hex[:12]
    job = {"id": job_id,
           "kind": kind,                 # ask | followup | map | send | pull | ocr | other
           "status": "running",          # running | cancelling | done | error | cancelled
           "created_at": time.time(), "finished_at": None, "meta": dict(meta or {}),
           "result": None,               # done: {"run", "model", "id"} of the chat
           "error": None,                # error: its text
           "cancel_token": rl.CancelToken(), "cond": threading.Condition(), "history": [], "done": False}

    def emit(kind: str, **data):
        with job["cond"]:
            job["history"].append({"t": round(time.time(), 2), "kind": kind, **data})
            if kind in TERMINAL_STATUSES and job["status"] not in TERMINAL_STATUSES:
                job["status"] = kind
                if kind == "done" and all(k in data for k in ("run", "model", "id")):
                    job["result"] = {k: data[k] for k in ("run", "model", "id")}
                elif kind == "error":
                    job["error"] = str(data.get("text") or "")
            job["cond"].notify_all()

    return job_id, job, emit


def _prune_jobs() -> None:
    """Forget finished jobs: the old ones, then the oldest beyond a cap. Call with _jobs_lock held."""
    finished = sorted((j for j in _jobs.values() if j["done"]), key=lambda j: j["finished_at"])
    cutoff, extra = time.time() - JOB_TTL_SECONDS, len(finished) - MAX_FINISHED_JOBS
    for i, j in enumerate(finished):
        if i < extra or j["finished_at"] < cutoff:
            del _jobs[j["id"]]


def _register_job(job: dict) -> None:
    with _jobs_lock:
        _prune_jobs()
        _jobs[job["id"]] = job


def _finish_job(job: dict) -> None:
    """The worker has ended, after its last event. A job that ended without a terminal event (a prepared
    review) counts as done; its history is left as it is."""
    with job["cond"]:
        job["finished_at"] = time.time()
        job["done"] = True
        if job["status"] not in TERMINAL_STATUSES:
            job["status"] = "done"
        job["cond"].notify_all()


def active_jobs() -> list[dict]:
    """The running asks and follow-ups, newest first."""
    with _jobs_lock:
        jobs = [j for j in _jobs.values() if j["kind"] in RESEARCH_KINDS]
    out = []
    for j in jobs:
        with j["cond"]:
            if j["status"] not in TERMINAL_STATUSES:
                out.append({k: j[k] for k in ("id", "kind", "status", "created_at", "meta")})
    return sorted(out, key=lambda j: j["created_at"], reverse=True)


def job_snapshot(job_id: str) -> dict:
    """One job as it stands. A finished ask is still found on disk after it is forgotten here (or after a
    restart). KeyError when there is neither."""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is not None:
        with job["cond"]:
            return {**{k: job[k] for k in ("id", "kind", "status", "created_at", "finished_at", "meta", "result",
                                           "error")}, "events_count": len(job["history"])}
    if not re.fullmatch(r"[0-9a-f]{12}", job_id):
        raise KeyError(job_id)
    memos = sorted(RUNS.glob(f"*-chat/*/live-{job_id}/memo.md"), reverse=True)
    if not memos:
        raise KeyError(job_id)
    folder = memos[0].parent
    q = _live_question(folder) or {}
    doc_id, finished = q.get("doc"), memos[0].stat().st_mtime
    if isinstance(doc_id, str) and doc_id.startswith(MATTER_PREFIX):
        title = _matter_detail(q)["doc_title"]
    else:
        title = _doc_field(doc_id, "title") if doc_id in DOC_IDS else doc_id
    try:
        created = datetime.fromisoformat(q["created"]).timestamp()
    except (KeyError, TypeError, ValueError):
        created = finished
    return {"id": job_id, "kind": "ask", "status": "done", "created_at": created, "finished_at": finished,
            "meta": {"doc": doc_id, "doc_title": title, "question": q.get("question", ""), "model": q.get("model")},
            "result": {"run": folder.parent.parent.name, "model": folder.parent.name, "id": folder.name},
            "error": None, "events_count": 0}


def cancel_job(job_id: str) -> tuple[dict, HTTPStatus]:
    """Ask a research job to stop. It ends with a "cancelled" event, unless its memo was already being
    written: then it ends "done"."""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is None:
        raise ChatError(HTTPStatus.NOT_FOUND, "not found")
    if job["kind"] not in RESEARCH_KINDS:
        raise ChatError(HTTPStatus.CONFLICT, "this job cannot be cancelled")
    with job["cond"]:
        if job["status"] in TERMINAL_STATUSES:
            return {"id": job_id, "status": job["status"]}, HTTPStatus.OK
        first = job["status"] == "running"
        job["status"] = "cancelling"
    if first:
        job["cancel_token"].cancel()
    return {"id": job_id, "status": "cancelling"}, HTTPStatus.ACCEPTED


def _savant_client():
    if SAVANT_CLIENT_FACTORY is not None:
        return SAVANT_CLIENT_FACTORY()
    import openai
    return openai.OpenAI(api_key=os.environ["SUBQ_API_KEY"], base_url=bm.BASE_URL, max_retries=0,
                         timeout=3600)


def start_map_job(matter_id: str) -> str:
    """Prepare: redact and check on this machine, then wait for approval. Never calls Savant."""
    # Settled now: a change in Settings while the job runs must not make the review name another model than it used.
    model_name = matters.names_model_name_default()
    factory = NAMES_MODEL_FACTORY or (lambda name=model_name: matters.ollama_names_model(name))
    job_id, job, emit = _new_job("map", {"matter": matter_id})
    matters.begin_map(matter_id, job_id)          # raises MatterError on 400/404/409
    _register_job(job)

    def work():
        try:
            matters.run_prepare(matter_id, emit, factory, names_model_name=model_name)
        finally:
            _finish_job(job)

    threading.Thread(target=work, daemon=True).start()
    return job_id


def start_send_job(matter_id: str, review_id, confirm_budget: bool = False) -> str:
    """Send exactly the approved preparation to Savant."""
    job_id, job, emit = _new_job("send", {"matter": matter_id})
    # The approval binding; raises 400/404/409.
    rev = matters.begin_send(matter_id, job_id, review_id, confirm_budget=confirm_budget)
    _register_job(job)

    def work():
        try:
            try:
                client = _savant_client()
            except Exception as e:  # noqa: BLE001
                err = f"Savant client could not be created: {type(e).__name__}: {e}"
                matters._set(matter_id, map_status="failed", map_error=err)
                matters.ACTIVE.pop(matter_id, None)
                emit("error", text=err, canRetry=True)
                return
            matters.run_send(matter_id, rev, emit, client)
        finally:
            usage_ledger.release_budget(job_id)
            _finish_job(job)

    threading.Thread(target=work, daemon=True).start()
    return job_id


def documents_status() -> dict:
    missing = [d for d in DOC_IDS if not (rb.bi.EXTRACT_DIR / f"{d}.txt").is_file()]
    return {"ready": not missing, "missing": missing}


def _code_state() -> dict[str, tuple[int, int]]:
    """Size and time of LocalMemo's own Python files."""
    out = {}
    for folder in CODE_FOLDERS:
        for p in folder.glob("*.py"):
            try:
                st = p.stat()
            except OSError:
                continue
            out[str(p)] = (st.st_mtime_ns, st.st_size)
    return out


CODE_FOLDERS = (Path(__file__).resolve().parent, ROOT / "harness")
_CODE_AT_START = _code_state()


def environment() -> dict:
    import urllib.request
    host = config.ollama_host()
    try:
        with urllib.request.urlopen(f"{host}/api/tags", timeout=2) as r:
            models = [m["name"] for m in json.load(r).get("models", [])]
        ollama = "running"
    except (OSError, ValueError):
        models, ollama = [], "not_running"
    rec = config.recommendation()
    return {"default_model": config.server_default_model(),
            "context_window": config.context_window(),
            "recommendation": rec,
            "model_sizes_gb": dict(hardware.SIZES_GB),
            "ollama": ollama,
            "local_models": models,
            "documents": documents_status(),
            "savant": bool(os.environ.get("SUBQ_API_KEY")),
            "active_pull_job": _pull["job"],
            "active_ocr_job": _ocr_install["job"],
            "docs": [{"id": d, "title": _doc_field(d, "title")} for d in DOC_IDS],
            "demo_available": demo_available(),
            "restart_needed": _code_state() != _CODE_AT_START}       # updated since this process started


def usage_summary(month: str | None = None) -> dict:
    """What Savant calls cost, with each matter's and document's present name."""
    def name(kind: str, target_id: str) -> str:
        try:
            if kind == "public":
                return _doc_field(target_id, "title") if target_id in DOC_IDS else target_id
            return matters.get(target_id)["name"]
        except (matters.MatterError, OSError, ValueError, KeyError):
            return target_id if kind == "public" else "Deleted matter"
    try:
        return usage_ledger.summarize(usage_ledger.read_entries(), month, name)
    except ValueError as e:
        raise ChatError(HTTPStatus.BAD_REQUEST, str(e)) from None


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "SavantLocal/1"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _json(self, obj, status=HTTPStatus.OK):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _static(self, rel: str):
        if not (STATIC / "index.html").is_file():
            return self._json({"error": "app/web/dist is missing: build it with pnpm build in app/web"},
                              HTTPStatus.NOT_FOUND)
        p = (STATIC / (rel or "index.html")).resolve()
        if STATIC.resolve() not in p.parents or not p.is_file():
            return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
                 ".json": "application/json", ".woff2": "font/woff2", ".woff": "font/woff",
                 ".png": "image/png", ".ico": "image/x-icon",
                 ".webmanifest": "application/manifest+json"}.get(p.suffix, "application/octet-stream")
        body = p.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self) -> bool:
        # Refuse requests addressed to any other host name (DNS-rebinding guard).
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._host_ok():
            return self._json({"error": "forbidden"}, HTTPStatus.FORBIDDEN)
        path = unquote(urlparse(self.path).path)
        parts = [p for p in path.split("/") if p]
        if parts and parts[0] == "api" and not self._origin_ok():
            return self._json({"error": "forbidden"}, HTTPStatus.FORBIDDEN)
        try:
            if not parts or parts[0] != "api":
                return self._static("/".join(parts))
            if parts[1:2] == ["demo"]:
                return self._get_demo(parts[2:])
            if parts[1:] == ["runs"]:
                return self._json(list_runs())
            if parts[1:2] == ["env"]:
                return self._json(environment())
            if parts[1:] == ["settings"]:
                settings, persisted = settings_store.load_with_meta()
                return self._json({**settings, "persisted": persisted})
            if parts[1:] == ["usage"]:
                asked = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                return self._json(usage_summary((asked.get("month") or [None])[0]))
            if parts[1:] == ["matters"]:
                return self._json({"public": matters.PUBLIC_AUTHORITIES,
                                   "client": [matters.to_wire(m) for m in matters.list_matters()]})
            if parts[1] == "matters" and len(parts) == 3:
                return self._json(matters.to_wire(matters.get(parts[2])))
            if parts[1] == "matters" and len(parts) == 4 and parts[3] == "answers":
                return self._text_file(*matters.answers_text(parts[2]))
            if parts[1] == "matters" and len(parts) >= 4 and parts[3] == "review":
                return self._get_review(parts)
            if parts[1] == "matters" and len(parts) == 6 and parts[3] == "files" and parts[5] == "ocr":
                return self._json({"lines": matters.ocr_lines(parts[2], parts[4])})
            if parts[1] == "matters" and len(parts) == 6 and parts[3] == "files" and parts[5] == "raw":
                return self._raw_file(parts[2], parts[4])
            if parts[1] == "matters" and len(parts) == 6 and parts[3] == "files" and parts[5] == "text":
                return self._get_file_text(parts[2], parts[4])
            if parts[1] == "matters" and len(parts) == 9 and parts[3] == "files" and parts[5] == "ocr" \
                    and parts[8] == "image":
                return self._png(matters.ocr_line_image(parts[2], parts[4], *self._ocr_position(parts[6:8])))
            if parts[1:] == ["setup", "ocr"]:
                return self._json(ocr_setup_status())
            if parts[1:2] == ["explorer"] and len(parts) in (3, 4) and (len(parts) == 3 or parts[3] == "context"):
                return self._get_explorer(parts)
            if parts[1:] == ["dictation", "status"]:
                return self._json(DICTATION.status() if DICTATION else
                                  {"state": "unavailable", "model": "", "reason": "dictation is not loaded"})
            if parts[1:] == ["search"]:
                asked = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                return self._json(search_memos((asked.get("q") or [""])[0]))
            if parts[1] == "item" and len(parts) == 5:
                item_folder(*parts[2:])
                return self._json(item_detail(*parts[2:]))
            if parts[1] == "item" and len(parts) == 6 and parts[5] == "export":
                return self._get_export(*parts[2:5])
            if parts[1] == "source" and len(parts) == 4 and is_doc_handle(parts[2]):
                try:
                    return self._json(source(parts[2], parts[3]))
                except ChatError as e:
                    return self._json({"error": e.message, **e.extra}, e.status)
            if parts[1] == "document":
                return self._get_document()
            if parts[1] == "jobs" and len(parts) == 4 and parts[3] == "events":
                return self._stream(parts[2])
            if parts[1:] == ["jobs", "active"]:
                return self._json({"jobs": active_jobs()})
            if parts[1] == "jobs" and len(parts) == 3:
                return self._json(job_snapshot(parts[2]))
        except SourceUnavailable as e:
            return self._json({"error": str(e)}, HTTPStatus.NOT_FOUND)
        except KeyError:
            return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        except (matters.MatterError, ChatError) as e:
            return self._json({"error": e.message, **e.extra}, e.status)
        except explorer.ExplorerError as e:
            return self._json({"error": e.message}, e.status)
        return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    @staticmethod
    def _ocr_position(parts: list[str]) -> tuple[int, int]:
        """The 1-based page and line in an OCR line's URL."""
        if not all(re.fullmatch(r"[0-9]{1,6}", p) for p in parts):
            raise matters.MatterError(HTTPStatus.NOT_FOUND, "not found")
        return int(parts[0]), int(parts[1])

    def _png(self, body: bytes):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _text_file(self, name: str, text: str):
        """A text file to save, to this computer only."""
        return self._download(name, text.encode("utf-8"), "text/plain; charset=utf-8")

    def _get_export(self, run: str, model: str, qid: str):
        """/api/item/<run>/<model>/<qid>/export?format=docx|md[&privacy=1]: the memo as a file. The privacy and
        mapping record is left out unless it is asked for."""
        item_folder(run, model, qid)
        asked = parse_qs(urlparse(self.path).query, keep_blank_values=True)
        fmt = asked.get("format")
        if fmt not in (["docx"], ["md"]):
            raise ChatError(HTTPStatus.BAD_REQUEST, "format must be docx or md")
        if asked.get("privacy") not in (None, ["1"]):
            raise ChatError(HTTPStatus.BAD_REQUEST, "privacy must be 1 or left out")
        privacy = "privacy" in asked
        item = item_detail(run, model, qid)
        name = export_memo.export_filename(item.get("title") or item["question"], run, fmt[0])
        if fmt == ["docx"]:
            return self._download(name, export_memo.render_docx(item, include_privacy=privacy),
                                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        return self._download(name, export_memo.render_markdown(item, include_privacy=privacy).encode("utf-8"),
                              "text/markdown; charset=utf-8")

    def _download(self, name: str, body: bytes, ctype: str):
        ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition",
                         f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name, safe="")}')
        self.end_headers()
        self.wfile.write(body)

    def _raw_file(self, mid: str, fid: str):
        """The original of a PDF or image file, to this computer only. Fixed types, never sniffed; PDFs
        get a strict policy without sandbox (it would block the browser's PDF viewer), images a sandbox."""
        path, f = matters.raw_file(mid, fid)
        body = path.read_bytes()
        ext = f["ext"]
        ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", f["name"]) or "file"
        disposition = "attachment" if ext in (".tif", ".tiff") else "inline"
        csp = ("default-src 'none'; img-src 'self'; object-src 'self'; style-src 'unsafe-inline'"
               if ext == ".pdf" else "sandbox; default-src 'none'; img-src 'self'")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", matters.RAW_TYPES[ext])
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", csp)
        self.send_header("Content-Disposition",
                         f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(f["name"], safe="")}')
        self.end_headers()
        self.wfile.write(body)

    def _get_explorer(self, parts: list[str]):
        """Overrides recorded in a map, for a public authority or a mapped client matter. Read-only: no job,
        no Savant call, no name-model call."""
        if len(parts) == 3:
            return self._json(explorer.load(parts[2]))
        q = parse_qs(urlparse(self.path).query)
        return self._json(explorer.context(parts[2], (q.get("pair") or [None])[0], (q.get("side") or [None])[0]))

    @staticmethod
    def _window_numbers(asked: dict) -> dict[str, int]:
        """?from= and ?count= as whole numbers, those that were given."""
        numbers = {}
        for name in ("from", "count"):
            if name in asked:
                if not re.fullmatch(r"-?[0-9]{1,9}", asked[name][0]):
                    raise ChatError(HTTPStatus.BAD_REQUEST, f"{name} must be a whole number")
                numbers[name] = int(asked[name][0])
        if numbers.get("count", 1) < 1:
            raise ChatError(HTTPStatus.BAD_REQUEST, "count must be at least 1")
        return numbers

    def _get_file_text(self, mid: str, fid: str):
        """/api/matters/<id>/files/<fid>/text?from=&count=&q= : a file's extracted text, to this computer only."""
        asked = parse_qs(urlparse(self.path).query, keep_blank_values=True)
        numbers = self._window_numbers(asked)
        return self._json(matters.file_text_window(mid, fid, numbers.get("from", 1), numbers.get("count", 200),
                                                   (asked.get("q") or [None])[0]))

    def _get_document(self):
        """/api/document/<handle>/<key>?from=&count= . The key may hold an encoded slash, so the path is split
        before it is decoded."""
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.split("/") if p]
        if len(parts) != 4 or not is_doc_handle(parts[2]):
            raise KeyError(url.path)
        numbers = self._window_numbers(parse_qs(url.query, keep_blank_values=True))
        try:
            return self._json(document(parts[2], parts[3], numbers.get("from"), numbers.get("count", WINDOW)))
        except ChatError as e:
            return self._json({"error": e.message, **e.extra}, e.status)
        except KeyError:
            return self._json({"error": "not_found"}, HTTPStatus.NOT_FOUND)

    def _get_demo(self, rest: list[str]):
        """Read-only demo routes. Registered for GET only: no POST/PATCH/DELETE branch exists for them,
        and nothing here reaches jobs, matters or dictation."""
        if not demo_available():
            return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        try:
            if rest == ["runs"]:
                return self._json(list_runs("demo"))
            if rest == ["manifest"]:
                return self._json(load_manifest())
            if rest == ["answers"]:
                return self._json(_read_json(DEMO / "answers.json"))
            if rest[:1] == ["item"] and len(rest) == 4:
                item_folder(*rest[1:], scope="demo")
                return self._json(item_detail(*rest[1:], scope="demo"))
            if rest[:1] == ["source"] and len(rest) == 3 and rest[1] in DOC_IDS:
                return self._json(demo_source(rest[1], rest[2]))
        except KeyError:
            pass
        return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def _get_review(self, parts: list[str]):
        """Comparison data for the redaction waiting for approval. Local only; never calls Savant."""
        mid = parts[2]
        if len(parts) == 4:
            rev = matters._review_or_409(mid)
            wire = {k: v for k, v in rev.items() if not k.startswith("_") and k not in ("matter_hash", "prompt_sha256")}
            return self._json({"reviewId": rev["review_id"], **(matters._review_summary(mid) or {}),
                               "files": wire["files"], "problems": wire.get("problems") or [],
                               "problemsMore": wire.get("problemsMore") or 0,
                               "repaired": wire.get("repaired") or [], "exact": wire.get("exact") or [],
                               **matters.suggestions_wire(rev, matters.get(mid))})
        if len(parts) == 5 and parts[4] == "search":            # before the file route
            qs = parse_qs(urlparse(self.path).query)
            return self._json(matters.search_review(mid, (qs.get("q") or [""])[0], exact=qs.get("exact") == ["1"]))
        if len(parts) == 5:
            return self._json(matters.review_file(mid, parts[4]))
        raise KeyError(self.path)

    def _origin_ok(self) -> bool:
        """No Origin (same-origin GET, curl) is allowed; otherwise http(s) on a loopback host, any port
        (the Vite dev server on 5175 proxies here)."""
        origin = self.headers.get("Origin")
        if origin is None or origin == "":
            return True
        try:
            u = urlparse(origin)
            return u.scheme in ("http", "https") and u.hostname in ("127.0.0.1", "localhost")
        except ValueError:
            return False

    def _gate(self) -> bool:
        if not self._host_ok() or not self._origin_ok():
            self.close_connection = True
            self._json({"error": "forbidden"}, HTTPStatus.FORBIDDEN)
            return False
        return True

    def do_POST(self):
        # One gate for every POST: Host, then Origin, then dispatch through a table of known routes.
        if not self._gate():
            return None
        path = urlparse(self.path).path
        routes = {"/api/ask": self._post_ask, "/api/dictation/transcribe": self._post_transcribe,
                  "/api/matters": self._post_matter, "/api/setup/pull": self._post_pull,
                  "/api/setup/key": self._post_key, "/api/setup/ocr": self._post_ocr_install}
        route = routes.get(path)
        parts = [p for p in path.split("/") if p]
        if route is None and len(parts) == 6 and parts[:2] == ["api", "chat"] and parts[5] == "followup":
            route = lambda: self._post_followup(*parts[2:5])  # noqa: E731
        if route is None and len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "cancel":
            route = lambda: self._post_cancel(parts[2])  # noqa: E731
        if route is None and len(parts) == 4 and parts[:2] == ["api", "matters"]:
            route = {"files": lambda: self._post_files(parts[2]), "map": lambda: self._post_map(parts[2]),
                     "questions": lambda: self._json(
                         matters.to_wire(matters.answer_map_questions(parts[2], self._read_json_body()))),
                     "intake": lambda: self._json(matters.to_wire(matters.set_intake(parts[2], self._read_json_body()))),
                     "approve": lambda: self._post_approve(parts[2])}.get(parts[3])
        if route is None and len(parts) == 6 and parts[:2] == ["api", "matters"] and parts[3] == "files" \
                and parts[5] == "reextract":
            route = lambda: self._post_reextract(parts[2], parts[4])  # noqa: E731
        if route is None and parts[:2] == ["api", "matters"] and parts[3:] == ["review", "discard"]:
            route = lambda: self._post_discard(parts[2])  # noqa: E731
        if route is None and parts[:2] == ["api", "matters"] and parts[3:] == ["review", "edit"]:
            route = lambda: self._post_review_edit(parts[2])  # noqa: E731
        if route is None and parts[:2] == ["api", "matters"] and parts[3:] == ["review", "distinct"]:
            route = lambda: self._post_review_distinct(parts[2])  # noqa: E731
        if route is None:
            self.close_connection = True
            return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        return self._matter_call(route)

    def do_PATCH(self):
        if not self._gate():
            return None
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        if parts == ["api", "settings"]:
            return self._matter_call(self._patch_settings)
        if len(parts) == 3 and parts[:2] == ["api", "matters"]:
            return self._matter_call(lambda: self._patch_matter(parts[2]))
        if len(parts) == 5 and parts[:2] == ["api", "matters"] and parts[3] == "files":
            return self._matter_call(lambda: self._patch_file(parts[2], parts[4]))
        if len(parts) == 8 and parts[:2] == ["api", "matters"] and parts[3] == "files" and parts[5] == "ocr":
            return self._matter_call(lambda: self._patch_ocr_line(parts[2], parts[4], parts[6:8]))
        if len(parts) == 5 and parts[:2] == ["api", "chat"]:
            return self._matter_call(lambda: self._patch_chat(*parts[2:]))
        return self._reject(HTTPStatus.NOT_FOUND, "not found")

    def do_DELETE(self):
        if not self._gate():
            return None
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        if parts == ["api", "setup", "key"]:
            return self._matter_call(self._delete_key)
        if len(parts) == 3 and parts[:2] == ["api", "matters"]:
            return self._matter_call(lambda: self._delete_matter(parts[2]))
        if len(parts) == 5 and parts[:2] == ["api", "matters"] and parts[3] == "files":
            return self._matter_call(lambda: self._json(
                {"matter": matters.to_wire(matters.remove_file(parts[2], parts[4]))}))
        if len(parts) == 5 and parts[:2] == ["api", "chat"]:
            return self._matter_call(lambda: self._delete_chat(*parts[2:]))
        return self._reject(HTTPStatus.NOT_FOUND, "not found")

    def _matter_call(self, fn):
        try:
            return fn()
        except (matters.MatterError, ChatError) as e:
            return self._reject(e.status, e.message, **e.extra)

    def _content_length(self, limit: int) -> int:
        """Content-Length, checked: required, no Transfer-Encoding, digits, at most limit."""
        if self.headers.get("Transfer-Encoding") is not None:
            raise matters.MatterError(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required")
        raw = self.headers.get("Content-Length")
        if raw is None:
            raise matters.MatterError(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required")
        if not re.fullmatch(r"[0-9]{1,10}", raw.strip()):
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "bad Content-Length")
        n = int(raw)
        if n > limit:
            raise matters.MatterError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large")
        return n

    def _read_exact(self, n: int) -> bytes:
        body = self.rfile.read(n) if n else b""
        if len(body) != n:
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "incomplete body")
        return body

    def _read_json_body(self) -> dict:
        body = self._read_exact(self._content_length(MAX_JSON_BYTES))
        try:
            data = json.loads(body or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "body is not valid JSON") from None
        if not isinstance(data, dict):
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "expected a JSON object")
        return data

    def _post_matter(self):
        m = matters.create(matters.from_wire(self._read_json_body(), partial=False))
        return self._json(matters.to_wire(m), HTTPStatus.CREATED)

    def _patch_matter(self, mid: str):
        fields = matters.from_wire(self._read_json_body(), partial=True)
        return self._json(matters.to_wire(matters.update(mid, fields)))

    def _patch_file(self, mid: str, fid: str):
        body = self._read_json_body()
        fields = {"skipRedaction": "skip_redaction", "category": "category"}
        if not body or set(body) - set(fields):
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "expected skipRedaction, category or both")
        m = matters.update_file(mid, fid, **{fields[k]: v for k, v in body.items()})
        return self._json({"matter": matters.to_wire(m)})

    def _post_reextract(self, mid: str, fid: str):
        n = self._content_length(MAX_JSON_BYTES) if self.headers.get("Content-Length") else 0
        self._read_exact(n)                      # read so the connection stays in step; never used
        m, changed = matters.reextract_file(mid, fid)
        return self._json({"changed": changed, "matter": matters.to_wire(m)})

    def _patch_settings(self):
        body = self._read_json_body()
        if not body:
            raise ChatError(HTTPStatus.BAD_REQUEST, "expected at least one setting")
        try:
            return self._json({**settings_store.update(body), "persisted": True})
        except settings_store.SettingsError as e:
            raise ChatError(HTTPStatus.BAD_REQUEST, str(e)) from None

    def _patch_ocr_line(self, mid: str, fid: str, position: list[str]):
        body = self._read_json_body()
        if set(body) != {"text"}:
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "expected only text")
        m = matters.review_ocr_line(mid, fid, *self._ocr_position(position), body["text"])
        return self._json({"matter": matters.to_wire(m), "lines": matters.ocr_lines(mid, fid)})

    def _post_review_edit(self, mid: str):
        body = self._read_json_body()
        if set(body) - {"reviewId", "ops"}:
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "unexpected fields")
        m, unkept = matters.reapply_review(mid, body.get("reviewId"), body.get("ops"))
        return self._json({"matter": matters.to_wire(m), "review": matters._review_summary(mid),
                           "unkeptUnredacted": unkept})

    def _post_review_distinct(self, mid: str):
        body = self._read_json_body()
        if set(body) - {"reviewId", "id"}:
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "unexpected fields")
        return self._json(matters.mark_distinct(mid, body.get("reviewId"), body.get("id")))

    def _delete_matter(self, mid: str):
        matters.delete(mid)
        explorer.invalidate(mid)
        forget_matter_doc(mid)
        return self._json({"deleted": mid})

    def _post_files(self, mid: str):
        # Everything that can be decided from the URL and headers is checked before the body is read.
        matters.get(mid)
        q = parse_qs(urlparse(self.path).query)
        name = matters.clean_filename((q.get("name") or [None])[0])
        ext = matters.file_ext(name)
        category = matters.check_category((q.get("category") or [None])[0])
        with matters.lock(mid):
            matters._refuse_if_active(mid)             # before the body is read
        if ext in ocr.IMAGE_EXTENSIONS:          # an image can only be read with OCR: refuse before the body
            st = ocr.status()
            if not st["available"]:
                raise matters._ocr_required("image", st)
        data = self._read_exact(self._content_length(matters.MAX_UPLOAD_BYTES))
        f, m, duplicate = matters.add_file(mid, name, data, category)
        queued = not duplicate and matters.text_status(f) == "reading"
        if queued:
            matters.ensure_ocr_worker(mid)
            m = matters.get(mid)
        wire_file = next(x for x in matters.to_wire(m)["files"] if x["id"] == f["id"])
        status = HTTPStatus.OK if duplicate else HTTPStatus.ACCEPTED if queued else HTTPStatus.CREATED
        return self._json({"duplicate": duplicate, "file": wire_file, "matter": matters.to_wire(m)}, status)

    def _post_map(self, mid: str):
        # Prepare runs on this machine only, so it needs no API key. A body, if any, is not used;
        # read it so the connection stays in step.
        n = self._content_length(MAX_JSON_BYTES) if self.headers.get("Content-Length") else 0
        self._read_exact(n)
        job = start_map_job(mid)
        return self._json({"job": job}, HTTPStatus.ACCEPTED)

    def _post_approve(self, mid: str):
        if SAVANT_CLIENT_FACTORY is None and not os.environ.get("SUBQ_API_KEY"):
            raise matters.MatterError(HTTPStatus.SERVICE_UNAVAILABLE,
                                      "Sending needs SUBQ_API_KEY in the server's environment.")
        body = self._read_json_body()
        confirm = body.get("confirmBudget", False)
        if set(body) - {"reviewId", "confirmBudget"} or not isinstance(confirm, bool):
            raise matters.MatterError(HTTPStatus.BAD_REQUEST, "expected reviewId and, optionally, confirmBudget")
        job = start_send_job(mid, body.get("reviewId"), confirm_budget=confirm)
        return self._json({"job": job}, HTTPStatus.ACCEPTED)

    def _post_discard(self, mid: str):
        n = self._content_length(MAX_JSON_BYTES) if self.headers.get("Content-Length") else 0
        self._read_exact(n)
        m = matters.discard_review(mid)
        return self._json({"status": m["map_status"]})

    def _post_ask(self):
        body = self._read_json_body()
        doc_id, question = body.get("doc"), str(body.get("question") or "").strip()
        if not is_doc_handle(doc_id) or not question:
            raise ChatError(HTTPStatus.BAD_REQUEST, "choose a document and write a question")
        model = str(body.get("model") or "").strip() or config.local_model()
        if not _SAFE.match(model):
            raise ChatError(HTTPStatus.BAD_REQUEST, "bad model name")
        job = start_job(doc_id, question, model)   # a matter's refusals come back as HTTP statuses
        return self._json({"job": job}, HTTPStatus.ACCEPTED)

    def _post_followup(self, run: str, model: str, qid: str):
        chat_folder(run, model, qid)               # 400/403/404 before the body is read
        body = self._read_json_body()
        job = start_followup(run, model, qid, str(body.get("message") or ""))
        return self._json({"job": job}, HTTPStatus.ACCEPTED)

    def _post_cancel(self, job_id: str):
        n = self._content_length(MAX_JSON_BYTES) if self.headers.get("Content-Length") else 0
        self._read_exact(n)                      # read so the connection stays in step; never used
        return self._json(*cancel_job(job_id))

    def _patch_chat(self, run: str, model: str, qid: str):
        chat_folder(run, model, qid)               # 400/403/404 before the body is read
        body = self._read_json_body()
        if set(body) != {"title"} or not isinstance(body["title"], str):
            raise ChatError(HTTPStatus.BAD_REQUEST, "expected only title, as text")
        title = rename_chat(run, model, qid, body["title"])
        return self._json({"run": run, "model": model, "id": qid, "title": title})

    def _delete_chat(self, run: str, model: str, qid: str):
        delete_chat(run, model, qid)
        return self._json({"deleted": {"run": run, "model": model, "id": qid}})

    def _post_pull(self):
        body = self._read_json_body()
        job = start_pull(str(body.get("model") or ""))
        return self._json({"job": job}, HTTPStatus.ACCEPTED)

    def _post_ocr_install(self):
        n = self._content_length(MAX_JSON_BYTES) if self.headers.get("Content-Length") else 0
        self._read_exact(n)                      # read so the connection stays in step; never used
        job = start_ocr_install()
        return self._json({"job": job}, HTTPStatus.ACCEPTED)

    def _post_key(self):
        body = self._read_json_body()
        try:
            key = config.check_secret(body.get("key"))
            config.write_env(config.ENV_PATH, {"SUBQ_API_KEY": key})
        except config.EnvError as e:
            raise ChatError(HTTPStatus.BAD_REQUEST, str(e)) from None
        os.environ["SUBQ_API_KEY"] = key
        return self._json({"savant": True})

    def _delete_key(self):
        n = self._content_length(MAX_JSON_BYTES) if self.headers.get("Content-Length") else 0
        self._read_exact(n)
        config.write_env(config.ENV_PATH, remove=("SUBQ_API_KEY",))
        os.environ.pop("SUBQ_API_KEY", None)
        return self._json({"savant": False})

    def _reject(self, http_status, message, **extra):
        # Unread request bytes must not be taken for the next request on this connection.
        self.close_connection = True
        return self._json({"error": message, **extra}, http_status)

    def _post_transcribe(self):
        """Audio in, text out. Every check runs before the body is read. Nothing is written to disk."""
        svc = DICTATION
        if svc is None or svc.state != "ready":
            st = svc.status() if svc else {"state": "unavailable", "reason": "dictation is not loaded"}
            return self._reject(HTTPStatus.SERVICE_UNAVAILABLE, st["reason"] or st["state"],
                                state=st["state"], reason=st["reason"])
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype not in dictation.DEMUXERS:
            return self._reject(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "unsupported audio type")
        if self.headers.get("Transfer-Encoding") is not None:
            return self._reject(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required")
        raw = self.headers.get("Content-Length")
        if raw is None:
            return self._reject(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required")
        if not re.fullmatch(r"[0-9]{1,10}", raw.strip()):
            return self._reject(HTTPStatus.BAD_REQUEST, "bad Content-Length")
        n = int(raw)
        if n > MAX_AUDIO_BYTES:
            return self._reject(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "audio too large")
        if n == 0:
            return self._json({"text": ""})
        body = self.rfile.read(n)
        if len(body) != n:
            return self._reject(HTTPStatus.BAD_REQUEST, "incomplete body")
        try:
            return self._json({"text": svc.transcribe(body, ctype)})
        except dictation.DictationError as e:
            return self._json({"error": e.message}, e.status)

    def _stream(self, job_id: str):
        """A job's events from the start, or after Last-Event-ID, which the browser sends when it reconnects.
        Any number of pages may follow one job."""
        with _jobs_lock:
            job = _jobs.get(job_id)
        if not job:
            raise KeyError(job_id)
        last = self.headers.get("Last-Event-ID") or ""
        sent = int(last) + 1 if re.fullmatch(r"[0-9]{1,9}", last) else 0
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while True:
                with job["cond"]:
                    sent = min(sent, len(job["history"]))
                    if sent >= len(job["history"]) and not job["done"]:
                        job["cond"].wait(timeout=15)
                    batch, done = job["history"][sent:], job["done"]
                # Written without the lock: a stalled page must never hold up the worker or a cancel.
                if batch:
                    self.wfile.write("".join(f"id: {n}\ndata: {json.dumps(ev)}\n\n"
                                             for n, ev in enumerate(batch, sent)).encode("utf-8"))
                    self.wfile.flush()
                    sent += len(batch)
                elif not done:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                if done:                       # set only after the last event, so the batch held them all
                    return
        except OSError:                        # the page went away
            return


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    global DICTATION
    if dictation is not None:
        DICTATION = dictation.DictationService()
        DICTATION.start()  # checks, then loads the speech model in the background
    stale = matters.recover_stale()
    if stale:
        print(f"{stale} matter(s) left mapping by a previous run were reset to needs re-map", flush=True)
    chat.cleanup_deleting(RUNS)                 # chats whose files could not all be deleted last time
    for mid in matters.pending_ocr_matters():   # OCR left unfinished by a previous run carries on
        matters.ensure_ocr_worker(mid)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Open http://127.0.0.1:{args.port}/  (this machine only; Ctrl+C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
