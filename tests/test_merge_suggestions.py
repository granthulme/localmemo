"""Suggested merges: asking the local model, and what the review shows and does. All names are invented."""

import json
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "harness"))

import matters  # noqa: E402
import merge_suggestions as ms  # noqa: E402
from tests.test_matters import FakeNames  # noqa: E402
from tests import test_redaction_control as control  # noqa: E402


class Comparer(FakeNames):
    """Also answers the two questions about a pair. same and correct: {(name A, name B)} in the order asked."""
    name = "fake"

    def __init__(self, labels=None, same=(), correct=(), both=()):
        super().__init__(labels)
        self.same = {*same, *both, *((b, a) for a, b in both)}
        self.correct = {*correct, *both, *((b, a) for a, b in both)}
        self.calls, self.fail_after, self.garbled = [], None, False

    def chat(self, system, prompt, **kw):
        if system != ms.SYSTEM:
            return super().chat(system, prompt, **kw)
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise ConnectionError("gone")
        pair = tuple(prompt.split(f"Name {x}: \"")[1].split('"')[0] for x in "AB")
        audit = "currently recorded" in prompt
        self.calls.append(("audit" if audit else "same", *pair, prompt, kw))
        if self.garbled:
            return "not json"
        if audit:
            return json.dumps({"role_a": "SECRET-ROLE", "reason": "SECRET-REASON",
                               "answer": "correct" if pair in self.correct else "incorrect"})
        return json.dumps({"answer": "same" if pair in self.same else "different"})


def ent(value, kind="PERSON", *sentences):
    return {"value": value, "kind": kind, "sentences": list(sentences) or [f"{value} signed."]}


MILLIE, MIREILLE, JEAN = ent("Millie Dupont"), ent("Mireille Dupont"), ent("Jean Strand")
PAIR = ("Millie Dupont", "Mireille Dupont")


class SuggestTest(unittest.TestCase):
    def run_it(self, model, ents=(MIREILLE, MILLIE, JEAN), distinct=(), cache=None, **kw):
        return ms.suggest(model, list(ents), set(distinct), {} if cache is None else cache, **kw)

    def test_likely_needs_every_answer_in_both_orders(self):
        out, unchecked = self.run_it(Comparer(both=[PAIR]))
        self.assertEqual(unchecked, 0)
        self.assertEqual(out, [{"a": PAIR[0], "b": PAIR[1], "kind": "PERSON", "status": "likely",
                                "sentence_a": "Millie Dupont signed.", "sentence_b": "Mireille Dupont signed."}])
        rev = PAIR[::-1]
        self.assertEqual(self.run_it(Comparer(same=[PAIR]))[0], [])
        self.assertEqual(self.run_it(Comparer(same=[rev]))[0], [])
        for correct in ([], [PAIR], [rev]):
            out, _ = self.run_it(Comparer(same=[PAIR, rev], correct=correct))
            self.assertEqual([s["status"] for s in out], ["check"], correct)

    def test_earlier_answers_are_kept_when_the_check_of_the_last_pair_fails(self):
        model, cache = Comparer(both=[PAIR]), {"earlier": "same"}
        model.fail_after = 2
        out, unchecked = self.run_it(model, (MIREILLE, MILLIE), cache=cache)
        self.assertEqual(([s["status"] for s in out], unchecked), (["check"], 0))
        self.assertIn("earlier", cache)
        model.fail_after = None
        self.run_it(model, (MIREILLE, MILLIE), cache=cache)
        self.assertNotIn("earlier", cache)

    def test_how_the_model_is_called(self):
        m = Comparer(both=[PAIR])
        self.run_it(m, budget_s=10, clock=lambda: 0)
        for question, *_, kw in m.calls:
            self.assertEqual(kw, {"json_mode": True, "think": False, "timeout": 10,
                                  "max_tokens": 60 if question == "same" else 400})
        self.assertEqual(m.calls[0][1:3], PAIR)                          # the pair that looks related goes first

    def test_nothing_the_model_wrote_is_kept(self):
        cache = {}
        out, _ = self.run_it(Comparer(both=[PAIR]), cache=cache)
        self.assertNotIn("SECRET", json.dumps([out, cache]))
        self.assertNotIn("Dupont", json.dumps(cache))

    def test_kinds_and_marked_pairs_are_not_asked(self):
        m = Comparer()
        self.run_it(m, [MIREILLE, MILLIE, ent("Dupont Foods", "PARTY")], [ms.pair_key("PERSON", *PAIR)])
        self.assertEqual(m.calls, [])

    def test_unreadable_answers_suggest_nothing_and_are_asked_again(self):
        m, cache = Comparer(both=[PAIR]), {}
        m.garbled = True
        self.assertEqual(self.run_it(m, cache=cache), ([], 0))
        self.assertEqual(cache, {})
        m.garbled = False
        self.assertEqual(len(self.run_it(m, cache=cache)[0]), 1)

    def test_a_failing_model_keeps_what_was_found(self):
        m = Comparer(both=[PAIR])
        m.fail_after = 4                                                 # the first pair is complete
        out, unchecked = self.run_it(m)
        self.assertEqual(([s["status"] for s in out], unchecked), (["likely"], 2))
        m = Comparer(both=[PAIR])
        m.fail_after = 0
        self.assertEqual(self.run_it(m), ([], 3))

    def test_time_limit(self):
        for allowed, status, unchecked in ((1, [], 3), (2, ["check"], 2), (3, ["check"], 2), (4, ["likely"], 2)):
            m = Comparer(both=[PAIR])
            out, left = self.run_it(m, budget_s=allowed, clock=lambda m=m: len(m.calls))
            self.assertEqual(([s["status"] for s in out], left), (status, unchecked), allowed)

    def test_answers_are_reused(self):
        cache = {}
        self.run_it(Comparer(both=[PAIR]), cache=cache, budget_s=3, clock=iter(range(99)).__next__)
        self.assertTrue(cache)                                           # kept though the run stopped early
        self.run_it(Comparer(both=[PAIR]), cache=cache)
        again = Comparer()
        out, unchecked = self.run_it(again, [JEAN, MILLIE, MIREILLE], cache=cache, budget_s=0)
        self.assertEqual((again.calls, len(out), unchecked), ([], 1, 0))
        self.run_it(again, [MILLIE], cache=cache)
        self.assertEqual(cache, {})                                      # nothing left to compare: pruned

    def test_sentences_come_from_the_replaced_places(self):
        body = "Intro. " + "x" * 900 + " Mireille Dupont " + "y" * 900 + ".\nDupont paid. Dupont left.\n"
        a, b = body.index("Mireille"), body.index("Dupont paid")
        spans = [[(a, a + 15, 0, 0, "[PERSON_1]"), (b, b + 6, 0, 0, "[PERSON_1]")], [(0, 6, 0, 0, "[PERSON_1]")]]
        out = ms.entities({"[PERSON_1]": "Mireille Dupont"}, matters._placeholder_kind, [body, "Dupont is public."],
                          spans, [False, True])
        self.assertEqual(len(out), 1)
        first, second = out[0]["sentences"]
        self.assertIn("Mireille Dupont", first)
        self.assertLessEqual(len(first), 300)
        self.assertEqual(second, "Dupont paid.")


LABELS = {"Millie Dupont": "PERSON", "Mireille Dupont": "PERSON", "Dupont": "PERSON", "Mireille": "PERSON",
          "Millie": "PERSON", "Jean Strand": "PERSON", "Larkspur Foods": "ORGANISATION"}
TEXT = ("The owner Mireille Dupont runs Larkspur Foods.\nThen Millie Dupont, the owner, wrote to Jean Strand.\n"
        "Jean Strand replied.\n")


class ReviewFlowTest(control.Control):
    def setUp(self):
        super().setUp()
        self.names = Comparer(LABELS, both=[PAIR])
        self.f = self.add("letter.txt", TEXT)

    def suggestions(self):
        return matters.suggestions_wire(self.rev(), matters.get(self.mid))["suggestions"]

    def test_suggested_then_merged(self):
        self.prepare()
        (s,) = self.suggestions()
        self.assertEqual((s["status"], s["kind"]), ("likely", "PERSON"))
        self.assertEqual({s["from"]["name"], s["into"]["name"]}, set(PAIR))
        self.assertIn(s["from"]["name"], s["from"]["sentence"])
        asked = len(self.names.calls)
        self.edit({"op": "kind", "term": "Larkspur Foods", "kind": "PLACE"})
        self.assertEqual(len(self.suggestions()), 1)                     # an unrelated edit keeps it
        self.edit({"op": "merge", "term": s["from"]["name"], "into": s["into"]["name"]})
        self.assertEqual(self.suggestions(), [])
        self.assertEqual(len(self.names.calls), asked)                   # edits never call the model
        table = json.loads((self.rev()["_dir"] / "redaction_map.local.json").read_text())
        self.assertEqual(sum("Dupont" in v for v in table.values()), 1)

    def test_gone_when_kept_or_given_another_type(self):
        for op in ({"op": "keep", "term": "Millie Dupont"}, {"op": "kind", "term": "Millie Dupont", "kind": "PLACE"}):
            matters.update(self.mid, matters.from_wire({"entities": [], "neverRedact": []}, partial=True))
            self.prepare()
            self.assertEqual(len(self.suggestions()), 1)
            self.edit(op)
            self.assertEqual(self.suggestions(), [], op)

    def test_not_the_same_lasts(self):
        self.prepare()
        rid, sid, before = self.rev()["review_id"], self.suggestions()[0]["id"], matters.get(self.mid)
        self.assertEqual(matters.mark_distinct(self.mid, rid, sid), {"suggestions": [], "suggestionsUnchecked": 0})
        self.assertEqual(matters.mark_distinct(self.mid, rid, sid)["suggestions"], [])       # again: harmless
        after = matters.get(self.mid)
        self.assertEqual((self.rev()["review_id"], after["updated_at"]), (rid, before["updated_at"]))
        self.assertEqual(matters.matter_hash(after, "x"), matters.matter_hash(before, "x"))
        self.names.calls.clear()
        self.prepare()
        self.assertEqual(self.suggestions(), [])
        self.assertFalse([c for c in self.names.calls if set(c[1:3]) == set(PAIR)])

    def test_marking_is_refused_when_stale_or_full(self):
        self.prepare()
        rid, sid = self.rev()["review_id"], self.suggestions()[0]["id"]
        self.assertEqual(self.code(lambda: matters.mark_distinct(self.mid, "0" * 24, sid)), 409)
        self.assertEqual(self.code(lambda: matters.mark_distinct(self.mid, None, sid)), 400)
        m = matters.get(self.mid)
        m["distinct_names"] = [[f"a{n}", f"b{n}"] for n in range(matters.MAX_DISTINCT)]
        matters._save(m)
        self.assertEqual(self.code(lambda: matters.mark_distinct(self.mid, rid, sid)), 422)
        self.assertEqual(len(matters.get(self.mid)["distinct_names"]), matters.MAX_DISTINCT)

    def test_two_suggestions_that_become_one(self):
        stored = [{"a": "A Dupont", "b": "B Strand", "kind": "PERSON", "status": "likely", "sentence_a": "1", "sentence_b": "2"},
                  {"a": "C Dupont", "b": "B Strand", "kind": "PERSON", "status": "check", "sentence_a": "3", "sentence_b": "4"}]
        now = ms.Current([["A Dupont", "PERSON", "A Dupont"], ["C Dupont", "PERSON", "A Dupont"], ["B Strand", "PERSON", "B Strand"]],
                         {"[PERSON_1]": "A Dupont", "[PERSON_2]": "B Strand"}, matters._placeholder_kind)
        (s,) = ms.live(stored, now, [], {"b strand"})
        self.assertEqual((s["status"], s["into"]["name"]), ("check", "B Strand"))
        self.assertEqual(ms.live(stored, now, s["pairs"], set()), [])

    def test_accents_and_letter_case_in_any_spelling(self):
        stored = [{"a": "Rene\u0301 STRAßE", "b": "Jean-Paul Dupont Strand", "kind": "PERSON", "status": "likely",
                   "sentence_a": "1", "sentence_b": "2"}]
        now = ms.Current([["Ren\u00e9 Straße", "PERSON", "Ren\u00e9 Straße"],
                          ["Jean-Paul Dupont Strand", "PERSON", "Jean-Paul Dupont Strand"]],
                         {"[PERSON_1]": "Rene\u0301 Straße", "[PERSON_2]": "Jean-Paul Dupont Strand"},
                         matters._placeholder_kind)
        (s,) = ms.live(stored, now, [], {ms.nl.plain("Rene\u0301 Straße")})
        self.assertEqual(s["into"]["name"], "Ren\u00e9 Straße")               # the listed one, though it is shorter

    def test_a_value_that_is_only_recorded_through_another_name(self):
        now = ms.Current([["Dupont", "PERSON", "Mireille Dupont"]], {"[PERSON_1]": "Mireille Dupont"},
                         matters._placeholder_kind)
        self.assertEqual(now.find("Mireille Dupont"), ("PERSON", "Mireille Dupont", "[PERSON_1]"))

    def test_the_prompt_is_the_same_with_and_without_suggestions(self):
        self.prepare()
        prompt = self.prompt()
        self.names.fail_after = 0
        (self._folder() / "merge_checks.local.json").unlink()
        ev = self.prepare()
        self.assertEqual(ev[-1]["kind"], "review_ready")
        self.assertEqual(self.prompt(), prompt)
        self.assertFalse("Dupont" in prompt)
        self.assertGreater(matters.suggestions_wire(self.rev(), matters.get(self.mid))["suggestionsUnchecked"], 0)

    def _folder(self):
        return matters._folder(self.mid)

    def test_a_review_without_the_file_still_opens(self):
        self.prepare()
        (self.rev()["_dir"] / matters.SUGGESTIONS_FILE).unlink()
        self.assertEqual(self.suggestions(), [])
        self.edit({"op": "keep", "term": "Jean Strand"})

    def test_files_sent_as_is_are_not_read(self):
        matters.set_file_redaction(self.mid, self.f["id"], True)
        self.prepare()
        self.assertEqual((self.names.calls, self.suggestions()), ([], []))

    def test_a_merge_moves_the_whole_group(self):
        self.add("more.txt", "Later Millie C. Dupont paid.\n")
        self.names.labels["Millie C. Dupont"] = "PERSON"
        self.prepare()
        self.edit({"op": "merge", "term": "Millie C. Dupont", "into": "Mireille Dupont"})
        (e,) = matters.get(self.mid)["entities"]
        self.assertEqual(e["name"], "Mireille Dupont")
        self.assertLessEqual({"Millie C. Dupont", "Millie Dupont"}, set(e["aliases"]))
        self.assertEqual(self.prompt().count("[PERSON_1]"), 3)

    def test_an_older_review_is_dropped_at_start(self):
        self.prepare()
        path = self.rev()["_dir"] / "review.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "matter_hash": "made by version 5"}))
        matters.recover_stale()
        self.assertIsNone(self.rev())
        self.assertEqual(matters.get(self.mid)["map_status"], "needs_remap")


class SeparateTest(control.Control):
    def setUp(self):
        super().setUp()
        self.names = Comparer({"Mireille Dupont": "PERSON", "Dupont": "PERSON", "Mireille": "PERSON"})
        self.f = self.add("a.txt", "It is signed by Mireille Dupont. Later Dupont paid. Then Mireille left. MIREILLE DUPONT\n")
        self.prepare()

    def mark(self):
        return max(matters.review_file(self.mid, self.f["id"])["marks"], key=lambda m: len(m["canonical"]))

    def test_separate_one_of_three(self):
        self.assertEqual(self.prompt().count("[PERSON_1]"), 4)
        self.assertEqual(set(self.mark()["separable"]), {"Dupont", "Mireille"})     # not the capitals
        self.edit({"op": "separate", "value": "Mireille Dupont", "name": "Dupont"})
        self.assertEqual((self.prompt().count("[PERSON_1]"), self.prompt().count("[PERSON_2]")), (3, 1))
        self.assertEqual(self.mark()["separable"], ["Mireille"])
        self.edit({"op": "separate", "value": "Mireille Dupont", "name": "Mireille"})
        self.assertEqual(self.prompt().count("[PERSON_1]"), 2)
        self.edit({"op": "merge", "term": "Dupont", "into": "Mireille Dupont"})
        self.assertEqual(self.prompt().count("[PERSON_1]"), 3)

    def test_two_in_one_request(self):
        apart = [{"op": "separate", "value": "Mireille Dupont", "name": n} for n in ("Dupont", "Mireille")]
        self.edit(*apart)
        ents = {e["name"]: e["aliases"] for e in matters.get(self.mid)["entities"]}
        self.assertEqual(set(ents), {"Mireille Dupont", "Dupont", "Mireille"})
        self.assertFalse({"Dupont", "Mireille"} & {a for v in ents.values() for a in v})
        self.assertEqual([self.prompt().count(f"[PERSON_{n}]") for n in (1, 2, 3)], [2, 1, 1])

    def test_with_another_edit_in_one_request(self):
        apart = {"op": "separate", "value": "Mireille Dupont", "name": "Mireille"}
        for ops in ([apart, apart], [{"op": "keep", "term": "Mireille"}, apart],
                    [{"op": "keep", "term": "Mireille Dupont"}, apart]):
            self.assertEqual(self.code(lambda: self.edit(*ops)), 400, ops)
        self.assertEqual(self.prompt().count("[PERSON_1]"), 4)                    # refused as a whole
        self.edit({"op": "keep", "term": "Dupont"}, apart)
        self.assertIn("Later Dupont paid", self.prompt())
        self.assertEqual((self.prompt().count("[PERSON_1]"), self.prompt().count("[PERSON_2]")), (2, 1))

    def test_company_suffixes_are_not_offered(self):
        names = [[n, "PARTY", "Larkspur Foods Pty Ltd"] for n in
                 ("Larkspur Foods Pty Ltd", "Larkspur Foods", "LARKSPUR FOODS LTD", "Larkspur")]
        self.assertEqual(matters._separable(names, "PARTY", "Larkspur Foods Pty Ltd"), ["Larkspur"])

    def test_refused(self):
        for value, name in (("Mireille Dupont", "Jean"), ("Mireille Dupont", "MIREILLE DUPONT"), ("Jean", "Dupont")):
            self.assertEqual(self.code(lambda: self.edit({"op": "separate", "value": value, "name": name})), 400)


class DistinctRouteTest(control.Control):
    setUpClass, tearDownClass, req = (control.RoutesTest.__dict__[n] for n in ("setUpClass", "tearDownClass", "req"))

    def test_route(self):
        self.names = Comparer(LABELS, both=[PAIR])
        self.add("letter.txt", TEXT)
        self.prepare()
        base = f"/api/matters/{self.mid}/review"
        status, body = self.req("GET", base)[:2]
        self.assertEqual(status, 200)
        rid, sid = body["reviewId"], body["suggestions"][0]["id"]
        self.assertNotIn("pairs", body["suggestions"][0])
        self.assertEqual(self.req("POST", base + "/distinct", {"reviewId": rid, "id": sid, "x": 1})[0], 400)
        self.assertEqual(self.req("POST", base + "/distinct", {"reviewId": "0" * 24, "id": sid})[0], 409)
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{base}/distinct", method="POST",
                                         data=json.dumps({"reviewId": rid, "id": sid}).encode(),
                                         headers={"Origin": "https://example.com", "Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(request, timeout=10)
        cm.exception.close()
        self.assertEqual(cm.exception.code, 403)
        status, body = self.req("POST", base + "/distinct", {"reviewId": rid, "id": sid})[:2]
        self.assertEqual((status, body), (200, {"suggestions": [], "suggestionsUnchecked": 0}))
        m = matters.get(self.mid)
        m["map_status"] = "mapped"
        matters._save(m)
        self.assertEqual(self.req("POST", base + "/distinct", {"reviewId": rid, "id": sid})[0], 409)


if __name__ == "__main__":
    unittest.main()
