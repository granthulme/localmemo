import assert from "node:assert/strict";
import test from "node:test";
import { filterSuggestions, suggestionCount, suggestionLabel, withSuggestions } from "../src/lib/mergeSuggestions.ts";

const side = (name, placeholder) => ({ name, placeholder, sentence: `${name} signed.` });
const a = { id: "1", status: "likely", kind: "PERSON", from: side("Millie Dupont", "[PERSON_2]"), into: side("Mireille Dupont", "[PERSON_1]") };
const b = { id: "2", status: "check", kind: "PARTY", from: side("LPH", "[PARTY_4]"), into: side("Larkspur Property Holdings", "[PARTY_1]") };

test("labels", () => {
  assert.equal(suggestionLabel("likely"), "Likely the same");
  assert.equal(suggestionLabel("check"), "Check this one");
  assert.equal(suggestionCount(1), "1 suggested merge");
  assert.equal(suggestionCount(3), "3 suggested merges");
});

test("the filter looks at both names and placeholders", () => {
  assert.deepEqual(filterSuggestions([a, b], "  "), [a, b]);
  assert.deepEqual(filterSuggestions([a, b], "millie"), [a]);
  assert.deepEqual(filterSuggestions([a, b], "larkspur"), [b]);
  assert.deepEqual(filterSuggestions([a, b], "party_4"), [b]);
  assert.deepEqual(filterSuggestions([a, b], "strand"), []);
});

test("not the same replaces the cached suggestions only", () => {
  const review = { reviewId: "r", files: [1], suggestions: [a, b], suggestionsUnchecked: 2 };
  assert.deepEqual(withSuggestions(review, { suggestions: [b], suggestionsUnchecked: 2 }), { ...review, suggestions: [b] });
  assert.equal(review.suggestions.length, 2);
  assert.equal(withSuggestions(undefined, { suggestions: [], suggestionsUnchecked: 0 }), undefined);
});
