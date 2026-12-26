"""Which names share a placeholder by rule, and middle initials. All names are invented."""

import itertools
import random
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "harness"))

import name_classify as nc  # noqa: E402
import name_links as nl  # noqa: E402
import redact  # noqa: E402


def groups(*names, kind="PERSON", listed=(), organisations=()):
    """The names as sets that share a placeholder, each set sorted."""
    ents = [nl.Entity(kind, n, [n], n in listed, n in listed) for n in names]
    ents += [nl.Entity("PARTY", n, [n], organisation=True) for n in organisations]
    shared = nl.auto_links(ents)
    out = {}
    for n in names:
        out.setdefault(shared.get((kind, n), n), []).append(n)
    return sorted(sorted(g) for g in out.values())


class Base(unittest.TestCase):
    def one(self, *names, **kw):
        self.assertEqual(groups(*names, **kw), [sorted(names)])

    def apart(self, *names, **kw):
        self.assertEqual(groups(*names, **kw), sorted([n] for n in names))


class PersonTest(Base):
    def test_written_forms_of_one_person(self):
        self.one("Mireille Dupont", "Mireille", "Dupont")
        self.one("Mireille Dupont", "Mireille C. Dupont", "Mr. Dupont", "M. Dupont")
        self.one("Mireille C. Dupont", "Mireille C. A. Dupont", "Mireille Dupont")
        self.one("Dupont, Mireille", "Mireille Dupont")
        self.one("Hi Mireille Dupont", "Mireille Dupont")

    def test_apostrophes_accents_and_hyphens(self):
        self.one("Siobhan O'Rourke", "Siobhan O’Rourke", "Siobhán Niamh O'Rourke", "Ms Orourke")
        self.one("Zoë", "Zoe")
        self.one("Mireille Dupont-Strand", "Mireille Dupont Strand", "M. Dupont-Strand", "Mireille Anne Dupont Strand")
        self.apart("Zoe", "Zoe Strand", "Zoë Dupont")
        self.apart("Orourke", "Jean Orourke", "Mireille O'Rourke")

    def test_ambiguous_names_stay_apart(self):
        self.apart("M. Strand", "Michael Strand", "Michelle Strand")
        self.apart("Dupont", "Mireille Dupont", "Jean Dupont")
        self.apart("Mireille Dupont", "Jean Dupont")
        self.apart("Mireille A. Dupont", "Mireille C. Dupont", "Mireille Dupont")

    def test_generations(self):
        self.apart("Mireille Dupont Jr.", "Mireille Dupont Sr.")
        self.apart("Mireille Dupont, Jr.", "Mireille Dupont, Sr.")
        self.apart("Dupont Jr.", "Mireille Dupont Sr.")
        self.one("Jean Dupont, Jr.", "Jean Dupont")
        self.assertEqual(nl.form("PERSON", "Jean Dupont, Jr."), nl.Form(("jean", "dupont"), "jr"))
        self.apart("Jean Dupont Jr", "Jean Dupont Sr", "Jean Dupont")

    def test_titles_are_not_parts_of_names(self):
        self.assertEqual(nl.form("PERSON", "St. Clair").words, ("st", "clair"))
        self.assertEqual(nl.form("PARTY", "St. Jude Medical Ltd").words, ("st", "jude", "medical"))
        self.assertEqual(nl.form("PERSON", "Dr").words, ("dr",))
        self.apart("Jean St. Clair", "Marie Clair")

    def test_organisation_stuck_to_a_person(self):
        self.one("Larkspur Mireille Dupont", "Mireille Dupont", organisations=["Larkspur, Inc."])
        self.apart("Larkspur Mireille Dupont", "Jean Dupont", organisations=["Larkspur, Inc."])

    def test_connectors_are_a_boundary(self):
        self.apart("Dupont and Strand", "Dupont")
        self.apart("Ludwig van Strand", "Strand")

    def test_listed_people(self):
        self.one("Mireille Dupont", "Mireille C. Dupont", "Dupont", listed=["Mireille Dupont"])
        self.assertEqual(nl.auto_links([nl.Entity("PERSON", "Mireille Dupont", anchor=True),
                                        nl.Entity("PERSON", "Mireille C. Dupont")]),
                         {("PERSON", "Mireille C. Dupont"): "Mireille Dupont"})
        self.apart("Mireille Dupont", "Mireille C. Dupont", "Mireille A. Dupont", listed=["Mireille Dupont"])
        self.apart("Mireille Dupont", "Mireille C. Dupont", listed=["Mireille Dupont", "Mireille C. Dupont"])
        self.apart("Mireille", "Mireille Dupont", listed=["Mireille"])

    def test_aliases_count(self):
        ents = [nl.Entity("PERSON", "Mireille Dupont", ["Mireille Dupont", "Millie Strand"], True, True),
                nl.Entity("PERSON", "M. Strand", ["M. Strand"])]
        self.assertEqual(nl.auto_links(ents), {("PERSON", "M. Strand"): "Mireille Dupont"})


class PartyTest(Base):
    def test_short_and_long(self):
        self.one("Larkspur", "Larkspur Holdings Pty Ltd", kind="PARTY")
        self.apart("Larkspur", "Larkspur Holdings", "Larkspur Foods", kind="PARTY")
        self.apart("Bank", "Bank of Larkspur", kind="PARTY")
        self.apart("Larkspur", "Larkspur Holdings", kind="PARTY", listed=["Larkspur"])
        self.one("Larkspur", "Larkspur Holdings", kind="PARTY", listed=["Larkspur Holdings"])

    def test_numbers_make_a_different_party(self):
        self.apart("Trust No 1", "Trust No 2", kind="PARTY")
        self.apart("Larkspur Trust", "Larkspur Trust No 2", kind="PARTY")
        self.apart("Larkspur Trust", "Larkspur Trust No", kind="PARTY")        # as the name finder reports it
        for short in ("Larkspur", "Larkspur Property"):
            self.apart(short, "Larkspur Property Holdings", "Larkspur Property Holdings 2", kind="PARTY")

    def test_kinds_are_never_mixed(self):
        self.assertEqual(nl.auto_links([nl.Entity("PERSON", "Larkspur"), nl.Entity("PARTY", "Larkspur Foods")]), {})


class StableTest(unittest.TestCase):
    NAMES = ["Mireille Dupont", "Mireille C. Dupont", "Dupont, Mireille", "Mireille", "Jean Strand", "J. Strand",
             "Hi Jean Strand", "Strand"]

    def test_any_order_gives_the_same_links(self):
        ents = [nl.Entity("PERSON", n, [n]) for n in self.NAMES]
        want = nl.auto_links(ents)
        self.assertEqual({want[("PERSON", n)] for n in ("Dupont, Mireille", "Mireille")}, {"Mireille C. Dupont"})
        rng = random.Random(4)
        for _ in range(30):
            rng.shuffle(ents)
            self.assertEqual(nl.auto_links(ents), want)

    def test_two_thousand_names_are_quick(self):
        letters = "abcdefghijklmnopqrst"
        syllables = ["".join(p) for p in itertools.product("bdklmnrst", "aeiou")]
        names = [f"{syllables[i % 45]}{syllables[i // 45 % 45]}n {syllables[i * 7 % 45]}{letters[i % 20]}{syllables[i % 41]}".title()
                 for i in range(2000)]
        start = time.perf_counter()
        nl.auto_links([nl.Entity("PERSON", n, [n]) for n in names])
        self.assertLess(time.perf_counter() - start, 1.0)


class RedactorTest(unittest.TestCase):
    def test_one_placeholder_and_the_fullest_name_is_restored(self):
        r = redact.Redactor(None)
        r.add_names([(n, "PERSON") for n in ("Dupont", "Mireille Dupont", "Mireille C. Dupont")])
        out = r.redact("Mireille C. Dupont signed. Mireille Dupont paid. Dupont left.")
        self.assertEqual(out, "[PERSON_1] signed. [PERSON_1] paid. [PERSON_1] left.")
        self.assertEqual(r.table, {"[PERSON_1]": "Mireille C. Dupont"})
        self.assertEqual(r.check(out), [])

    def test_the_accented_spelling_is_restored(self):
        for names in (("Zoe Strand", "Zoë Strand"), ("Zoë Strand", "Zoe Strand")):
            r = redact.Redactor(None)
            r.add_names([(n, "PERSON") for n in names])
            self.assertEqual(r.redact("Zoe Strand and Zoë Strand"), "[PERSON_1] and [PERSON_1]")
            self.assertEqual(r.table, {"[PERSON_1]": "Zoë Strand"})

    def test_a_name_sent_before_keeps_its_placeholder(self):
        r = redact.Redactor(None)
        r.reserve({"[PERSON_1]": "Dupont", "[PERSON_2]": "Mireille Dupont"},
                  [["Dupont", "PERSON", "Dupont", "any_case"], ["Mireille Dupont", "PERSON", "Mireille Dupont", "any_case"]])
        r.add_names([("Mireille Dupont", "PERSON"), ("Dupont", "PERSON"), ("Mireille C. Dupont", "PERSON")])
        self.assertEqual(r.redact("Dupont and Mireille Dupont"), "[PERSON_1] and [PERSON_2]")


class MiddleInitialTest(unittest.TestCase):
    def joined(self, text):
        return [p for p in nc.candidates(text) if any(len(w.strip(".")) == 1 for w in p.split())]

    def test_joined_as_well_as_apart(self):
        for name in ("Mireille C. Dupont", "Mireille C Dupont", "Mireille C. A. Dupont", "Mireille C.A. Dupont",
                     "Mireille É. Dupont", "Mireille E\u0301. Dupont"):
            got = nc.candidates(f"The deed names {name} as owner.")
            self.assertIn(name, got)
            self.assertIn("Mireille", got)
            self.assertIn("Dupont", got)

    def test_not_joined(self):
        for text in ("As in Schedule C. Payment is due.", "See Exhibit B. Dupont signed.",
                     "See Section A. Mireille signed.", "Ask Mireille's C. Dupont.", "Ask Mireille C.\nDupont signed."):
            self.assertEqual(self.joined(text), [], text)

    def test_the_initial_is_not_sent(self):
        class Model:
            def chat(self, system, prompt, **kw):
                import json
                rows = [ln for ln in prompt.splitlines() if ln[:1].isdigit() and '. "' in ln]
                return json.dumps({"labels": [{"n": n, "label": "PERSON"} for n in range(1, len(rows) + 1)]})
        for matter in ({}, {"entities": [{"name": "Mireille Dupont", "kind": "PERSON", "aliases": []}]},
                       {"entities": [{"name": "Mireille C. Dupont", "kind": "PERSON", "aliases": []}]}):
            text = "The deed names Mireille C. Dupont as owner. Mireille Dupont signed; then Dupont paid."
            found, _ = redact.model_identifiers(text, Model(), matter)
            r = redact.Redactor(matter)
            r.add_names([f for f in found if "Dupont" in f[0] or "Mireille" in f[0]])
            self.assertEqual(r.redact(text),
                             "The deed names [PERSON_1] as owner. [PERSON_1] signed; then [PERSON_1] paid.", matter)


if __name__ == "__main__":
    unittest.main()
