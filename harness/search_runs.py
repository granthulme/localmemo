"""Search the saved research memos by title, question, matter, words and cited provision.

Standard library only, and nothing leaves this computer. Only a memo's own files are read (question.json,
memo.md, followups.jsonl): never .env, trace.jsonl or a client's documents.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import unquote

import export_memo

CONTEXT = 75                   # characters shown on each side of a match
# match_in -> rank. A provision cited in part ("30" in "s 30") ranks below a title or question that says it.
EXACT_CITATION, TITLE, QUESTION, PARTIAL_CITATION, DOC, MEMO = 5, 4, 3, 2, 1, 0

Citation = tuple[str, str, int, int]       # decoded key, normalized key, label start, label end


# ---------------------------------------------------------------- a memo's words and citations

_LINE_MARKS = re.compile(r"^\s*(?:>\s*)*(?:[-*+]\s+)?(?:>\s*)*(?:#{1,6}\s+)?")
_TABLE_RULE = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_TOKEN = re.compile(r"\[(?P<label>(?:\\.|[^\]\\])*)\]\(#(?P<to>[^)\s]*)\)|\\(?P<escaped>[\\`*_\[\]<>|#])|(?P<mark>[*`|])")


def extract_searchable(md: str) -> tuple[str, list[Citation]]:
    """A memo as plain text on one line, and each source it cites with where its label is in that text.
    A link's address is never part of the text."""
    lines = [_LINE_MARKS.sub("", ln) for ln in md.splitlines() if not _TABLE_RULE.fullmatch(ln)]
    out: list[str] = []
    citations: list[Citation] = []

    def push(text: str):
        for c in text:
            if not c.isspace():
                out.append(c)
            elif out and out[-1] != " ":
                out.append(" ")

    def read(text: str):
        at = 0
        for m in _TOKEN.finditer(text):
            push(text[at:m.start()])
            at = m.end()
            if m["to"] is not None:
                start = len(out)
                read(m["label"])
                end = len(out)
                while end > start and out[end - 1] == " ":
                    end -= 1
                if m["to"].startswith("src=") and end > start:
                    key = unquote(m["to"][len("src="):].split("&")[0])
                    citations.append((key, normalize_citation(key), start, end))
            elif m["escaped"]:
                push(m["escaped"])
            elif m["mark"] == "|":
                push(" ")
        push(text[at:])

    read("\n".join(lines))
    return "".join(out).rstrip(), citations


# ---------------------------------------------------------------- folding and citation keys

def normalize_citation(s: str) -> str:
    s = " ".join(s.casefold().replace("§", "").split())
    return re.sub(r"\bss ", "s ", re.sub(r"\s*:\s*", ":", s))


def match_citation_key(norm_key: str, norm_q: str) -> Literal["exact", "partial", None]:
    """Whether a search names a cited provision, whole ("206.5" for d3:206.5) or up to a boundary ("206").
    Never from or to the middle of a number: "30" is not in "s 305"."""
    if len(norm_q) < 2:
        return None
    inner = re.match(r"d\d+:(.+)$", norm_key)
    if norm_q == norm_key or (inner and norm_q == inner.group(1)):
        return "exact"
    at = norm_key.find(norm_q)
    while at >= 0:
        end = at + len(norm_q)
        if (at == 0 or norm_key[at - 1] in ": .-") and (end == len(norm_key) or norm_key[end] in ": .-"):
            return "partial"
        at = norm_key.find(norm_q, at + 1)
    return None


_FOLD = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "\u00a0": " "})


def fold_with_map(text: str) -> tuple[str, list[int]]:
    """Text without the differences a search ignores, and for each of its characters the index of the original
    one: a folded character can be longer than the one it comes from."""
    folded: list[str] = []
    index: list[int] = []
    for i, c in enumerate(text):
        for f in c.translate(_FOLD).casefold():
            folded.append(f)
            index.append(i)
    return "".join(folded), index


# ---------------------------------------------------------------- one memo's searchable fields

class _Field:
    def __init__(self, text: str):
        self.text = text
        self.folded, self._index = fold_with_map(text)

    def find(self, folded_q: str) -> tuple[int, int] | None:
        """Where the words are. Never from the middle of a number: "06.5" is not in "206.5"."""
        at = self.folded.find(folded_q)
        while at > 0 and folded_q[0].isdigit() and self.folded[at - 1].isdigit():
            at = self.folded.find(folded_q, at + 1)
        return None if at < 0 else (self._index[at], self._index[at + len(folded_q) - 1] + 1)


def _line(text) -> str:
    return " ".join(str(text or "").split())


_cache: dict[str, tuple[tuple, dict]] = {}       # folder -> (file times, what the folder says)
_cache_lock = threading.Lock()


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def _entry(folder: Path) -> dict:
    """What a memo's own files say. The live name of a matter is never kept here: it can change at any time."""
    key = str(folder.resolve())
    times = tuple(_mtime(folder / name) for name in ("memo.md", "question.json", "followups.jsonl"))
    with _cache_lock:
        hit = _cache.get(key)
    if hit and hit[0] == times:
        return hit[1]
    q = json.loads((folder / "question.json").read_text(encoding="utf-8")) if times[1] is not None else {}
    body, citations = extract_searchable((folder / "memo.md").read_text(encoding="utf-8"))
    if times[2] is not None:
        # memo.md holds each follow-up under a heading that may cut the question short.
        for ln in (folder / "followups.jsonl").read_text(encoding="utf-8").split("\n"):
            extra = export_memo.followup_extra_question(json.loads(ln)) if ln.strip() else None
            if extra:
                body += " " + _line(extra)
    entry = {"title": _Field(_line(q.get("title"))), "question": q.get("question"), "doc": q.get("doc"),
             "matter_title": q.get("matter_title"), "plain_body": _Field(body), "citations": citations}
    with _cache_lock:
        _cache[key] = (times, entry)
    return entry


def invalidate(folder: Path) -> None:
    with _cache_lock:
        _cache.pop(str(folder.resolve()), None)


# ---------------------------------------------------------------- search

def _snippet(text: str, start: int, end: int) -> dict:
    a, b = max(0, start - CONTEXT), min(len(text), end + CONTEXT)
    return {"before": ("…" if a else "") + text[a:start], "match": text[start:end],
            "after": text[end:b] + ("…" if b < len(text) else "")}


def _hits(term: str, fields: dict[int, _Field], citations: list[Citation]) -> dict[int, tuple[int, int]]:
    """Every place a term is found: rank -> the span to show (a citation's is its label in the memo)."""
    found: dict[int, tuple[int, int]] = {}
    norm = normalize_citation(term)
    for _, key, start, end in citations:
        how = match_citation_key(key, norm)
        if how:
            found.setdefault(EXACT_CITATION if how == "exact" else PARTIAL_CITATION, (start, end))
    for rank, field in fields.items():
        span = field.find(term)
        if span:
            found[rank] = span
    return found


def _match(q: str, fields: dict[int, _Field], citations: list[Citation]) -> tuple[int, dict] | None:
    folded = fold_with_map(q)[0]
    hits = _hits(folded, fields, citations)
    if not hits:                     # not as one phrase: every word somewhere, in any field
        words = folded.split()
        if len(words) < 2:
            return None
        per_word = [_hits(w, fields, citations) for w in words]
        if not all(per_word):
            return None
        for h in per_word:
            for rank, span in h.items():
                hits.setdefault(rank, span)
    rank = max(hits)
    text = fields[MEMO if rank in (EXACT_CITATION, PARTIAL_CITATION) else rank].text
    return rank, _snippet(text, *hits[rank])


_MATCH_IN = {EXACT_CITATION: "citation", TITLE: "title", QUESTION: "question", PARTIAL_CITATION: "citation",
             DOC: "doc", MEMO: "memo"}


def search(items: list[dict], runs_root: Path, query: str,
           resolve_live_doc_title: Callable[[str], str | None], limit: int = 50) -> list[dict]:
    """The items (server.list_runs(), newest first) that match, best first."""
    q = " ".join(query.split())
    if not q:
        return []
    names: dict[str, str | None] = {}
    found = []
    for it in items:
        try:
            entry = _entry(runs_root / it["run"] / it["model"] / it["id"])
        except (OSError, ValueError):        # deleted or damaged since it was listed
            continue
        doc = it.get("doc") or entry["doc"] or ""
        if doc not in names:
            names[doc] = resolve_live_doc_title(doc)
        doc_title = names[doc] or entry["matter_title"] or ("Client matter" if doc.startswith("matter:") else doc)
        question = entry["question"] or it.get("question") or ""
        hit = _match(q, {TITLE: entry["title"], QUESTION: _Field(_line(question)), DOC: _Field(_line(doc_title)),
                         MEMO: entry["plain_body"]}, entry["citations"])
        if hit:
            rank, snippet = hit
            found.append((rank, {
                "run": it["run"], "model": it["model"], "id": it["id"], "doc": doc, "doc_title": doc_title,
                "title": entry["title"].text or None, "question": question,
                "kind": "chat" if it["run"].endswith("-chat") else "evaluation", "readers": it.get("readers") or [],
                "match_in": _MATCH_IN[rank], "snippet": snippet}))
    found.sort(key=lambda x: -x[0])          # stable: newest first within a rank
    return [hit for _, hit in found[:limit]]
