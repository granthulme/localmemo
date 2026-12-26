"""Pairs of redacted names that may be the same person or company, for the user to merge or not.

The local model compares the names two by two, reading the sentences they appear in, then checks each pair it
matched. It is a small model and is sometimes wrong, so it only suggests: nothing here changes a redaction, and
nothing it writes is shown. Everything stays on this machine."""

from __future__ import annotations

import difflib
import hashlib
import re
import time
from itertools import combinations
from typing import Callable

import name_links as nl

SUGGEST_BUDGET_S = 120
CALL_TIMEOUT_S = 30
MAX_SENTENCES = 3
SENTENCE_CHARS = 300
LIKELY, CHECK = "likely", "check"

SYSTEM = "You compare names found in the documents of one legal matter."
_RULES = ("The lines under each name are sentences it appears in. Names may be shortened, misspelled, nicknames, "
          "initials, acronyms or former names of each other. Relatives, related companies and similarly named people "
          "are different. ")
SAME = ("Do these two names refer to the same real person or organisation?\n\nName A: {a}\n\nName B: {b}\n\n" + _RULES
        + 'If the text does not settle it, answer "unsure".\n'
          'Return JSON only: {{"answer": "same" | "different" | "unsure"}}')
AUDIT = ("Names A and B are currently recorded as the same person or organisation. Is that record correct?\n\n"
         "Name A: {a}\n\nName B: {b}\n\n" + _RULES
         + "First compare what the sentences say about the role of each name, then answer. If the text does not settle "
           'it, answer "unsure".\nReturn JSON only: {{"role_a": "...", "role_b": "...", "reason": "one sentence", '
           '"answer": "correct" | "incorrect" | "unsure"}}')
QUESTIONS = {"same": (SAME, 60, {"same", "different", "unsure"}),
             "audit": (AUDIT, 400, {"correct", "incorrect", "unsure"})}
PROMPT_VERSION = hashlib.sha256("\n".join((SYSTEM, SAME, AUDIT)).encode("utf-8")).hexdigest()


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence around a name, on one line, at most SENTENCE_CHARS long."""
    a = max(text.rfind("\n", 0, start), text.rfind(". ", 0, start)) + 1
    b = min([x for x in (text.find("\n", end), text.find(". ", end)) if x >= 0] or [len(text)])
    room = max(0, SENTENCE_CHARS - (end - start)) // 2
    a, b = max(a, start - room), min(b + 1, end + room)
    return " ".join(text[a:b].split())[:SENTENCE_CHARS]


def entities(table: dict[str, str], kind_of: Callable[[str], str], bodies: list[str], spans: list,
             skipped: list[bool]) -> list[dict]:
    """The people and companies in a finished redaction: {value, kind, sentences}. The sentences are taken where
    the name was really replaced: one for each written form, longest first, then further ones."""
    places: dict[str, dict[str, list[tuple[int, int, int]]]] = {}
    for n, (body, found, skip) in enumerate(zip(bodies, spans, skipped)):
        if skip:
            continue
        for start, end, _, _, ph in found:
            if kind_of(ph) in nl.KINDS:
                at = places.setdefault(ph, {}).setdefault(" ".join(body[start:end].split()), [])
                if len(at) < MAX_SENTENCES:
                    at.append((n, start, end))
    out = []
    for ph, forms in places.items():
        ordered = [forms[f] for f in sorted(forms, key=lambda f: (-len(f), f))]
        picked: list[str] = []
        for k in range(MAX_SENTENCES):
            for at in ordered:
                if k < len(at) and len(picked) < MAX_SENTENCES:
                    n, start, end = at[k]
                    if (s := _sentence(bodies[n], start, end)) not in picked:
                        picked.append(s)
        out.append({"value": table[ph], "kind": kind_of(ph), "sentences": picked})
    return out


def _rank(kind: str, a: str, b: str) -> int:
    """How soon a pair is asked about: 0 when the names look related, 1 when they start alike, else 2."""
    x, y = nl.form(kind, a).flat, nl.form(kind, b).flat
    if not x or not y:
        return 2
    for short, long in ((x, y), (y, x)):
        if len(short) == 1 and len(long) > 1 and short[0].startswith("".join(w[0] for w in long)):
            return 0                                             # "LPH" and "Larkspur Property Holdings"
    if set(x) & set(y) or any(difflib.SequenceMatcher(None, v, w).ratio() >= 0.8 for v in x for w in y):
        return 0
    return 1 if x[0][0] == y[0][0] else 2


class _Unanswered(Exception):
    """No answer, and none will come in this run: out of time, or the model failed."""


def suggest(model, ents: list[dict], distinct: set[frozenset], cache: dict[str, str],
            budget_s: float = SUGGEST_BUDGET_S, clock: Callable[[], float] = time.monotonic,
            log: Callable[[str], None] = lambda s: None) -> tuple[list[dict], int]:
    """([{a, b, kind, status, sentence_a, sentence_b}], pairs not checked). `distinct` holds the pairs of values
    (see nl.trivial_key) the user marked as not the same. `cache` holds earlier answers and receives new ones; when
    every pair was reached it is left with only the ones used. Never raises: a failing model means fewer suggestions."""
    import run_branches as rb
    started, failed, used = clock(), False, set()

    def ask(question: str, a: dict, b: dict) -> str:
        nonlocal failed
        template, max_tokens, answers = QUESTIONS[question]
        shown = [f'"{e["value"]}"\n' + "\n".join(f"   - {s}" for s in e["sentences"]) for e in (a, b)]
        digest = hashlib.sha256("\x00".join((PROMPT_VERSION, str(getattr(model, "name", "")), question, *shown))
                                .encode("utf-8")).hexdigest()
        if digest in cache:
            used.add(digest)
            return cache[digest]
        left = budget_s - (clock() - started)
        if failed or left <= 0:
            raise _Unanswered
        try:
            raw = model.chat(SYSTEM, template.format(a=shown[0], b=shown[1]), json_mode=True, max_tokens=max_tokens,
                             think=False, timeout=min(CALL_TIMEOUT_S, left))
        except Exception as exc:  # noqa: BLE001 - suggestions are a help, never a reason to fail
            failed = True
            log(f"Stopped looking for names that may be the same ({type(exc).__name__})")
            raise _Unanswered from None
        try:
            answer = str(rb.strip_json(raw).get("answer", "")).strip().lower()
        except Exception:  # noqa: BLE001
            answer = ""
        if answer not in answers:
            return "unreadable"                                  # not cached: asked again next time
        cache[digest] = answer
        used.add(digest)
        return answer

    pairs = []
    ordered = sorted(ents, key=lambda e: (nl.trivial_key(e["kind"], e["value"]), e["value"]))
    for a, b in combinations(ordered, 2):
        if a["kind"] == b["kind"] and pair_key(a["kind"], a["value"], b["value"]) not in distinct:
            pairs.append((_rank(a["kind"], a["value"], b["value"]), a, b))
    pairs.sort(key=lambda p: p[0])                               # stable: the same order every time
    out, unchecked, complete = [], 0, True
    for n, (_, a, b) in enumerate(pairs, 1):
        try:
            matched = ask("same", a, b) == "same" and ask("same", b, a) == "same"
        except _Unanswered:
            unchecked += 1
            continue
        if matched:
            try:
                sure = ask("audit", a, b) == "correct" and ask("audit", b, a) == "correct"
            except _Unanswered:
                sure = complete = False
            out.append({"a": a["value"], "b": b["value"], "kind": a["kind"], "status": LIKELY if sure else CHECK,
                        "sentence_a": (a["sentences"] or [""])[0], "sentence_b": (b["sentences"] or [""])[0]})
        if n % 25 == 0:
            log(f"Compared {n} of {len(pairs)} pairs of names")
    if complete and not unchecked:
        for digest in set(cache) - used:
            del cache[digest]
    return out, unchecked


def pair_key(kind: str, a: str, b: str) -> frozenset:
    return frozenset((nl.trivial_key(kind, a), nl.trivial_key(kind, b)))


# ------------------------------------------------------------------ what still applies after edits

class Current:
    """The names of a redaction as they are now: which entity and placeholder each belongs to."""

    def __init__(self, names: list, table: dict[str, str], kind_of: Callable[[str], str]):
        self.placeholder = {(kind_of(ph), nl.plain(v)): ph for ph, v in table.items()}
        self.entity = {nl.plain(n[0]): (n[1], n[2]) for n in names}
        for _, kind, value, *_ in names:                         # an already sent value may not be a name of its own here
            self.entity.setdefault(nl.plain(value), (kind, value))

    def find(self, name: str) -> tuple[str, str, str] | None:
        """(kind, value, placeholder) of a person or company that is still redacted."""
        hit = self.entity.get(nl.plain(name))
        ph = self.placeholder.get((hit[0], nl.plain(hit[1]))) if hit else None
        return (*hit, ph) if ph and hit[0] in nl.KINDS else None

    def distinct(self, stored: list) -> set[frozenset]:
        """The pairs marked as not the same, as they were marked and as those names are recorded now."""
        out = set()
        for a, b in stored:
            for kind in nl.KINDS:
                out.add(pair_key(kind, a, b))
            x, y = self.find(a), self.find(b)
            if x and y and x[0] == y[0] and x[1] != y[1]:
                out.add(pair_key(x[0], x[1], y[1]))
        return out


def live(stored: list[dict], now: Current, distinct: list, listed: set[str]) -> list[dict]:
    """The suggestions that still apply, for the review: [{id, status, kind, from, into, pairs}]. `listed` holds the
    names of the matter list (nl.plain). `pairs` are the stored pairs behind one suggestion."""
    marked = now.distinct(distinct)
    out: dict[str, dict] = {}
    for s in stored:
        a, b = now.find(s["a"]), now.find(s["b"])
        if not a or not b or a[0] != b[0] or a[2] == b[2]:
            continue
        key = pair_key(a[0], a[1], b[1])
        if key in marked or pair_key(a[0], s["a"], s["b"]) in marked:
            continue
        sid = hashlib.sha256("\x00".join((a[0], *sorted(key))).encode("utf-8")).hexdigest()[:24]
        if sid in out:
            out[sid]["pairs"].append([s["a"], s["b"]])
            if s["status"] == CHECK:
                out[sid]["status"] = CHECK
            continue
        sides = [{"name": e[1], "placeholder": e[2], "sentence": s[f"sentence_{side}"]} for e, side in ((a, "a"), (b, "b"))]
        sides.sort(key=lambda x: (nl.plain(x["name"]) in listed, len(re.findall(r"\w+", x["name"])), len(x["name"])))
        out[sid] = {"id": sid, "status": s["status"], "kind": a[0], "from": sides[0], "into": sides[1],
                    "pairs": [[a[1], b[1]], [s["a"], s["b"]]]}
    return sorted(out.values(), key=lambda s: s["status"] != LIKELY)
