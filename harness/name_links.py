"""Which found names are the same person or company, by rule.

Pure functions: no model, no files. Names are compared in a cleaned form; the text that is redacted and the
value that is restored never change. A wrong link is worse than a missed one, so whatever is ambiguous stays
apart and is left to the suggestions in the review (see merge_suggestions.py)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from functools import lru_cache

import redaction_keep as rk
from name_classify import CONNECTORS

KINDS = ("PERSON", "PARTY")                  # the only kinds linked here
# Not rk.HONORIFICS: that also holds "St", "Mt", "Ft" and "No", which are parts of names.
TITLES = {"mr", "mrs", "ms", "mx", "miss", "dr", "prof", "sir", "dame", "lord", "lady", "hon", "rev", "judge", "justice"}
LABELS = {"hi", "hey", "hello", "dear", "from", "to", "cc", "am", "pm"}      # picked up from emails
NUMBER = {"no", "nos", "number"}             # "Larkspur Trust No": the name finder leaves the digit of "No 2" out
GENERATION = {"jr", "sr", "ii", "iii", "iv"}


@dataclass(frozen=True)
class Form:
    """A name as compared. words: a hyphenated word is one word ("dupont-strand"). generation: "jr", or ""."""
    words: tuple[str, ...]
    generation: str = ""
    clean: bool = True                       # nothing had to be dropped or reordered

    @property
    def flat(self) -> tuple[str, ...]:
        return tuple(p for w in self.words for p in w.split("-"))


def fold(s: str) -> str:
    """Casefolded, without accents or apostrophes: "O’Néill" and "Oneill" are the same."""
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"(?<=\w)['’](?=\w)", "", s).casefold()


def _split(s: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+(?:-[^\W_]+)*|&", fold(s)))


@lru_cache(maxsize=20_000)
def form(kind: str, name: str) -> Form:
    if kind != "PERSON":
        return Form(_split(rk.strip_suffix(name)))
    words, generation, clean = list(_split(name)), "", True
    if len(words) > 1 and words[-1] in GENERATION:
        generation = words.pop()
        name = re.sub(r"[\s,]+\S+\s*$", "", name.strip())
    if name.count(",") == 1:                                    # "Dupont, Mireille"
        last, first = (_split(p) for p in name.split(","))
        if len(last) == 1 and 1 <= len(first) <= 3:
            words, clean = [*first, *last], False
    while len(words) > 1 and (words[0] in TITLES or words[0] in LABELS):
        words, clean = words[1:], False
    return Form(tuple(words), generation, clean)


def _without_organisation(f: Form, organisations: set[tuple[str, ...]]) -> Form:
    """"Larkspur Mireille Dupont" is compared as "Mireille Dupont" when Larkspur is a known organisation."""
    for n in range(len(f.words) - 2, 0, -1):
        if f.words[:n] in organisations:
            return replace(f, words=f.words[n:], clean=False)
    return f


def _starts(long: Form, short: Form) -> tuple[str, ...] | None:
    """The words of `long` after `short`, when it begins with it at a word boundary; else None."""
    for n in range(1, len(long.words)):
        if Form(long.words[:n]).flat == short.flat:
            return long.words[n:]
    return None


def _ends(long: Form, short: Form) -> tuple[str, ...] | None:
    for n in range(1, len(long.words)):
        if Form(long.words[n:]).flat == short.flat:
            return long.words[:n]
    return None


def _alike(a: str, b: str) -> bool:
    """Equal, or one is the initial of the other."""
    return a == b or (len(a) == 1 and b.startswith(a)) or (len(b) == 1 and a.startswith(b))


def _full_name(a: Form, b: Form) -> bool:
    """Equal surnames, compatible given names, and middle names that do not conflict."""
    if a.words[-1] == b.words[-1]:
        x, y = a.words[:-1], b.words[:-1]
    else:
        for p, q in ((a, b), (b, a)):                           # "Dupont-Strand" and "Dupont Strand"
            parts = tuple(p.words[-1].split("-"))
            if len(parts) > 1 and q.words[-len(parts):] == parts:
                x, y = p.words[:-1], q.words[:-len(parts)]
                break
        else:
            return False
    if not x or not y or not _alike(x[0], y[0]) or CONNECTORS & {*x, *y}:
        return False
    few, many = sorted((x[1:], y[1:]), key=len)
    rest = iter(many)
    return all(any(_alike(m, other) for other in rest) for m in few)      # in order


def same_person(a: Form, b: Form) -> bool:
    if a.generation and b.generation and a.generation != b.generation:
        return False
    if a.flat == b.flat or _full_name(a, b):
        return True
    short, long = sorted((a, b), key=lambda f: len(f.flat))
    if len(short.flat) == 1 and len(short.flat[0]) < 2:
        return False
    after, before = _starts(long, short), _ends(long, short)
    return bool(after and after[0] not in CONNECTORS) or bool(before and before[-1] not in CONNECTORS)


def _prefix(short: Form, long: Form) -> tuple[str, ...] | None:
    """The extra words of a party's longer name, when the shorter is its leading words."""
    extra = _starts(long, short)
    return extra if extra and extra[0] not in CONNECTORS and len("".join(short.flat)) > 1 else None


def same_party(a: Form, b: Form) -> bool:
    if a.flat == b.flat:
        return True
    extra = _prefix(a, b) or _prefix(b, a)
    return bool(extra) and not any(w in NUMBER or any(c.isdigit() for c in w) for w in extra)


@dataclass
class Entity:
    kind: str
    value: str
    forms: list[str] = field(default_factory=list)        # every written form that counts when comparing
    anchor: bool = False                                  # on the matter list, or already sent: it never moves
    organisation: bool = False                            # certainly an organisation: listed, or has a company suffix


class _Unit:
    """Entities with one and the same form, compared as one."""

    def __init__(self, members: list[int], forms: set[Form], anchor: bool):
        self.members, self.forms, self.anchor = members, forms, anchor
        self.full = any(len(f.words) > 1 for f in forms)


def _find(parent: list[int], x: int) -> int:
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def _units(ents: list[Entity], forms: list[set[Form]]) -> list[_Unit]:
    parent, first = list(range(len(ents))), {}
    for i, fs in enumerate(forms):
        for f in fs:
            j = first.setdefault((f.flat, f.generation), i)
            parent[_find(parent, i)] = _find(parent, j)
    groups: dict[int, list[int]] = {}
    for i in range(len(ents)):
        groups.setdefault(_find(parent, i), []).append(i)
    out = []
    for g in groups.values():
        parts = [g] if sum(ents[i].anchor for i in g) < 2 else [[i] for i in g]
        out += [_Unit(p, set().union(*(forms[i] for i in p)), any(ents[i].anchor for i in p)) for p in parts]
    return out


def _may_join(kind: str, found: _Unit, anchor: _Unit) -> bool:
    """A longer found name joins an anchor only as a fuller form of the same full personal name."""
    same = same_person if kind == "PERSON" else same_party
    return any(same(f, a) and (len(f.flat) <= len(a.flat)
                               or (kind == "PERSON" and len(a.words) > 1 and _full_name(f, a)))
               for f in found.forms for a in anchor.forms)


def _link_kind(kind: str, ents: list[Entity], organisations: set[tuple[str, ...]]) -> list[list[int]]:
    forms = []
    for e in ents:
        fs = {form(kind, s) for s in {e.value, *e.forms}}
        if kind == "PERSON":
            fs = {_without_organisation(f, organisations) for f in fs}
        forms.append({f for f in fs if f.words})
    units = _units(ents, forms)

    # Names are compared only when they share a first or last word (or a part of a hyphenated one).
    index: dict[str, set[int]] = {}
    for u, unit in enumerate(units):
        for f in unit.forms:
            for w in {f.words[0], f.words[-1], *f.words[0].split("-"), *f.words[-1].split("-")}:
                index.setdefault(w, set()).add(u)
    same = same_person if kind == "PERSON" else same_party
    near: list[set[int]] = [{u} for u in range(len(units))]
    longer: list[set[int]] = [set() for _ in units]             # parties that begin with this one's words
    for bucket in index.values():
        ordered = sorted(bucket)
        for n, u in enumerate(ordered):
            for v in ordered[n + 1:]:
                if v in near[u]:
                    continue
                pairs = [(f, g) for f in units[u].forms for g in units[v].forms]
                if any(same(f, g) for f, g in pairs):
                    near[u].add(v)
                    near[v].add(u)
                if kind == "PARTY":
                    if any(_prefix(f, g) for f, g in pairs):
                        longer[u].add(v)
                    if any(_prefix(g, f) for f, g in pairs):
                        longer[v].add(u)

    def allowed(u: int, v: int) -> bool:
        """Not when a third party also begins with the shorter name ("Larkspur Holdings" and "... 2")."""
        return not (v in longer[u] and longer[u] != {v}) and not (u in longer[v] and longer[v] != {u})

    # 1. Full names: linked only when all the names they could be are each other's matches too.
    full = [u for u, unit in enumerate(units) if unit.full]
    around = {u: frozenset(v for v in near[u] if units[v].full) for u in full}
    clique: dict[frozenset, bool] = {}
    parent = list(range(len(units)))
    for u in full:
        for v in around[u]:
            if v <= u or around[u] != around[v] or not allowed(u, v):
                continue
            s = around[u]
            if s not in clique:
                clique[s] = all(s <= near[x] for x in s)
            if clique[s]:
                parent[_find(parent, v)] = _find(parent, u)
    linked: dict[int, list[int]] = {}
    for u in full:
        linked.setdefault(_find(parent, u), []).append(u)
    clusters: list[list[int]] = []
    for g in linked.values():
        anchors = [u for u in g if units[u].anchor]
        if len(anchors) > 1:
            clusters += [[u] for u in g]
        elif anchors:
            a = units[anchors[0]]
            joins = [u for u in g if units[u] is a or _may_join(kind, units[u], a)]
            clusters.append(joins)
            if rest := [u for u in g if u not in joins]:
                clusters.append(rest)
        else:
            clusters.append(g)

    # 2. One-word names: attached only when a single cluster fits.
    home = {u: n for n, c in enumerate(clusters) for u in c}
    attached: list[list[int]] = [[] for _ in clusters]
    for u, unit in enumerate(units):
        if unit.full:
            continue
        fits = {home[v] for v in near[u] if v in home}
        if len(fits) == 1 and not unit.anchor and all(allowed(u, v) for v in near[u] if v in home):
            attached[fits.pop()].append(u)
        else:
            clusters.append([u])
            attached.append([])
    return [[i for u in c + more for i in units[u].members] for c, more in zip(clusters, attached)]


def auto_links(entities: list[Entity]) -> dict[tuple[str, str], str]:
    """{(kind, value): shared value} for every entity that joins another. The order of `entities` does not matter."""
    organisations = {form("PARTY", s).words for e in entities if e.kind == "PARTY" and e.organisation
                     for s in (e.value, *e.forms)} - {()}
    out: dict[tuple[str, str], str] = {}
    for kind in KINDS:
        ents = sorted((e for e in entities if e.kind == kind), key=lambda e: e.value)
        for group in _link_kind(kind, ents, organisations):
            if len(group) < 2:
                continue

            def rank(i: int):
                f = form(kind, ents[i].value)
                f = _without_organisation(f, organisations) if kind == "PERSON" else f
                accents = sum(not c.isascii() for c in ents[i].value)        # "Zoë" is kept rather than "Zoe"
                return not ents[i].anchor, not f.clean, -len(f.words), -len(ents[i].value), -accents, ents[i].value
            shared = ents[min(group, key=rank)].value
            out.update({(kind, ents[i].value): shared for i in group if ents[i].value != shared})
    return out


def plain(name: str) -> str:
    """A name for looking it up: composed accents, casefolded, ’ as ', single spaces."""
    return " ".join(unicodedata.normalize("NFC", name).casefold().replace("’", "'").split())


def trivial_key(kind: str, name: str) -> str:
    """Equal for names that differ only by case, spacing or company suffix: those are always one entity."""
    s = rk.strip_suffix(name) if kind == "PARTY" else name
    return plain(s)
