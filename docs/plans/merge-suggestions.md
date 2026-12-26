# Plan: fewer duplicate placeholders (safer automatic linking, and suggested merges in the review)

## Context

Before a matter is sent to Savant, names are replaced by placeholders. One real person or company often gets several. Invented example: "Mireille Dupont", "Mireille C. Dupont", "Dupont" and "Millie Dupont" can become three placeholders. Savant then reads one party as three, and misses connections.

The review already lets the user fix this with "Merge into…" on a row. But nothing points to the rows worth looking at.

### What exists now

- `redact.Redactor._link_short_names` joins a found name to another entity only in these cases:
  - the found name is the leading words of **exactly one** other entity (or, for a person, the last words);
  - and the match does not cross a connector word (`CONNECTORS`: "of", "and", "&" …).

  A matter-list entity keeps its own placeholder.
- `redact._words` splits at `'` and `-`, so "O'Rourke" is two words and "Orourke" one. Accents are kept, so "Zoë" and "Zoe" differ. There is no digit guard: "Larkspur Trust" counts as the leading words of "Larkspur Trust No 2".
- `name_classify._phrases` stops at a single letter, because `_capitalised` needs two. "Mireille C. Dupont" becomes "Mireille" and "Dupont", and the redacted text reads `[PERSON_1] C. [PERSON_1]`. The initial is sent to Savant.
- `matters.run_prepare` finds names in every file, redacts, runs the final check and writes an immutable review folder. `matters.reapply_review` re-applies edits **without the local model** and writes a new review folder.
- `matters.recover_stale` drops a waiting review only when its folder is missing. It does not compare the review's `matter_hash`.
- `ReviewDialog.tsx`, `IdentifierPanel`: shows the open file's identifiers. "Merge into…" sends `{op: "merge", term, into}`.

### What was measured (prototype, `qwen3.5:4b`, five small matters, 57 real duplicate pairs)

| | Matters used while developing (27 pairs) | Two unseen matters (30 pairs) |
|---|---|---|
| Code rules only | 10 right, 0 wrong | 2 right, 0 wrong |
| Plus every suggestion the audit accepted (one name order) | 26 right, 0 wrong | 14 right, **4 wrong** |
| Plus all suggestions, judged correctly by a person | 26 right, 0 wrong | 18 right, 0 wrong |

- Run in one name order, the audit accepted 2 of 3 wrong suggestions. Requiring both orders would have flagged all 3, and also 7 of the 25 correct ones. That was seen after the fact and needs a fresh test.
- The model's written reasons sounded convincing even when wrong.
- The rules missed names with a hyphen or apostrophe.
- Percent similarity can't do this job. "Larkspur Property Holdings" and "Larkspur Property Holdings 2" score 97, while a full name and its first name alone scored 62.

So the rules are safe enough to act alone. The model is not: it may only suggest.

## Decisions (final, by the owner)

1. Keep the automatic code rules, and fix hyphens and apostrophes.
2. Model findings are only ever **suggestions**. The user accepts them one at a time. **No "accept all" button.**
3. Suggestions sit at the **top of the redacted-items list**. The whole list stays below, unchanged, and any item can still be merged by hand.
4. Each suggestion gets a label: "Likely the same" when the audit agrees in both name orders, otherwise "Check this one".
5. The audit never overrides a merge the user made.

Standing rules of the project:

- Nothing leaves the computer for this. Suggestions, sentences and answers stay in `*.local.json` files and are never part of a prompt to Savant.
- The local model writes nothing the reader sees. The review shows the documents' own sentences, not the model's reason.
- A wrong merge is worse than a missed one.
- No new Python or npm dependencies. `app/server.py` stays standard-library only and loopback only.
- All examples and test data are invented. Never use names from a real matter.

## Step 0: verify first

Work on branch `merge-suggestions`, in its own worktree, from `main` (793faf6). Check these, and correct the plan if any is wrong:

- `Redactor.__init__`, `_rebuild`, `_add`, `_link_short_names`, `CONNECTORS`, `reserve`, `_pinned`, `redact_spans`.
- Every existing test that exercises `_link_short_names` for PERSON or PARTY. This includes at least `test_matter_list_entity_is_not_relinked` and `test_short_name_already_emitted_keeps_its_placeholder` in `tests/test_redaction_rules.py`. List them. Section 1 must keep each one passing; any that would fail is reported, not quietly edited.
- `rk.HONORIFICS` (it includes St, Mt, Ft, No and Nos, which are not person titles), `rk.is_kept`, `rk.is_common_word`, `name_classify._FUNCTION`, `name_classify.UPPER`.
- `name_classify._phrases`, `candidates`, and how `model_identifiers` handles the candidates.
- In `matters.py`:
  - `redact_matter`, `_assemble_preparation`, and `run_prepare`, including where `MAX_PROMPT_TOKENS` is checked;
  - `reapply_review`, `apply_ops`, `review_file` (its cap of 10 `surfaces`), `matter_hash`;
  - `_LabelCache` (its pruning in `save`);
  - `recover_stale`, and the status it gives a dropped review.
- `run_branches.Model.chat`: its parameters (`json_mode`, `think`, `max_tokens`, `timeout`, default 1800 s).
- `_get_review` and `do_POST` in `app/server.py`; the React Query key `["review", matter.id, reviewId]` in `ReviewDialog.tsx`.
- Where `matter_hash` is compared, to confirm what a `PIPELINE_VERSION` bump does. A mapped matter must stay askable (`askable()` compares two stored hashes).

## Design

### 1. Linking rules: new `harness/name_links.py`

Pure functions, no model, no file access.

**`auto_links` takes over all linking of PERSON and PARTY.** `_link_short_names` keeps running, unchanged, only for the other kinds (PLACE and the rest). Its looser word splitting can then no longer link a PERSON or PARTY before the new rules see it.

**Word forms, for comparison only.** The text that is redacted, and the value restored, never change.

For both kinds:
- Fold accents (NFKD, drop combining marks) and case.
- Remove `'` and `’` inside a word: "O'Rourke" = "Orourke".
- A hyphenated word is one word, made of parts. It also equals the same parts written as consecutive separate words in the other name: "Dupont-Strand" = "Dupont Strand".
- A connector (`CONNECTORS`, ported from `redact.py`) is a hard boundary. No rule may match across one, so "Dupont and Strand" never links to "Dupont" or "Strand".

PERSON only:
- First, strip a trailing generation mark (Jr, Sr, II, III, IV, with or without a comma before it) and keep it as the name's generation mark.
- Then read "Last, First" as "First Last", but only when all of these hold:
  - there is exactly one comma;
  - the part before it is one word (a hyphenated word counts as one);
  - the part after it is one to three words.

  So "Mireille Dupont, Jr." is read as "Mireille Dupont" with mark Jr, and is never flipped.
- Drop leading titles from an explicit person-title set: Mr, Mrs, Ms, Mx, Miss, Dr, Prof, Sir, Dame, Lord, Lady, Hon, Rev, Judge, Justice. This set is not taken from `rk.HONORIFICS`, which holds St, Mt, Ft, No and Nos. "St. Clair" keeps "St".
- Drop leading label words picked up from emails: hi, hey, hello, dear, from, to, cc, am, pm.
- Drop a known organisation's name stuck to the front. "Larkspur Mireille Dupont" is compared as "Mireille Dupont" when "Larkspur, Inc." is also a found or listed organisation.
- Never drop the last remaining word. Organisation words are dropped only while at least two words remain; titles and labels while at least one remains.

PARTY only: remove the company suffix. No titles or labels are dropped, so "St. Jude Medical" and "Trust No 1" stay whole.

**`same_person(a, b)`.** One precondition comes before every rule below: when both names have a generation mark, the marks must be equal. If they differ, `same_person` is false whatever else matches. So "Mireille Dupont Jr." never matches "Mireille Dupont Sr.", and "Dupont Jr." never matches "Mireille Dupont Sr.".

Once the precondition holds, `same_person` is true if any of these holds:
- **Surnames equal and given names compatible** (the "full-name rule").
  - Surname: the last word. If one name ends in a hyphenated word of k parts, and the other ends in those k parts as separate words, those k words are its surname.
  - Given names: the first word of each, equal, or one is the initial of the other.
  - Middle names: those of the name with fewer must match, in order, a subsequence of the other's (equal, or one is the initial of the other). A name with no middle names is compatible with any. So "Mireille C. Dupont" matches both "Mireille C. A. Dupont" and "Mireille Dupont".
- **Today's rule, kept so existing behaviour stays:** one name is the leading words (two or more) of the other, or the last words of the other.
- **One-word names:** a one-word name of two letters or more equals the given name or surname of the other.

**`same_party(a, b)`:** equal after removing the company suffix, or one is the leading words of the other and the extra words contain no digit and no "No", "Nos" or "Number" (the name finder reports "Larkspur Trust No 2" without its digit).

**Numbered-sibling guard (PARTY).** This applies to every PARTY link made because one name is the leading words of another, whatever the prefix's length, in step 1 and in step 2 below.
- Party A may not link that way to a longer party B if any other party C also begins with A's words, even when C's extra words contain a digit.
- With "Larkspur Property Holdings" and "Larkspur Property Holdings 2" both present, both "Larkspur" and the two-word "Larkspur Property" are left alone for suggestions.
- Links where the two names are equal after removing the suffix are not affected.

**`auto_links(entities)`** returns the groups to join, only within PERSON or within PARTY.

Names whose word forms **and** generation marks are both identical are one **unit** from the start, so "Zoë" and "Zoe" are one unit. Everything below works on units. The generation mark is part of a unit's identity, so "Mireille Dupont Jr." and "Mireille Dupont Sr." are two units, and the `same_person` precondition keeps them apart.

1. **Clusters of full names.** Among units of two or more words, two units are linked only if both hold:
   - they are compatible, which for PARTY includes passing the numbered-sibling guard;
   - every unit compatible with either of them is compatible with all the others.

   "M. Strand" with both "Michael Strand" and "Michelle Strand" present links to neither.
2. **Attaching short names.** Each remaining unit (one word; a longer PARTY prefix that step 1 left apart is only suggested, the safer side) attaches to a cluster only if all of these hold:
   - it is compatible with **exactly one** cluster;
   - it is compatible with no full-name unit outside that cluster;
   - for PARTY, the numbered-sibling guard allows the link.

   So "Mireille" and "Dupont" both attach to the cluster of "Mireille Dupont", even though they are not compatible with each other. With "Mireille Dupont" and "Jean Dupont" both present, "Dupont" attaches to neither.

**Anchors.** A matter-list entity is an **anchor**, and so is an entity already pinned by an earlier request.
- An anchor never moves.
- A group with more than one anchor is not linked at all.
- All of a listed entity's aliases count when comparing.
- A found name that equals an anchor after normalisation, or is shorter than it, may join it through steps 1 and 2.
- A longer found name may join an anchor in one case only:
  - the anchor is a PERSON of two or more words;
  - the found name matches it under the full-name rule (equal surnames, compatible given names, compatible middle names or initials);
  - the clique condition of step 1 still holds.

  So found "Mireille C. Dupont" joins listed "Mireille Dupont". If found "Mireille A. Dupont" is also present, neither joins, because the two are not compatible with each other.
- In every other case a longer found name never joins a shorter anchor. That covers any PARTY anchor, any one-word PERSON anchor, and a PERSON anchor that matches only as the leading or last words of the found name. For example:
  - listed "Acme" and found "Acme Robotics" stay apart (`test_matter_list_entity_is_not_relinked`);
  - pinned "Pinecrest" and a later "Pinecrest Analytics, Inc." keep `[PARTY_1]` and `[PARTY_2]` (`test_short_name_already_emitted_keeps_its_placeholder`);
  - listed "Mireille" and found "Mireille Dupont" stay apart.

**Index.** Units are indexed by their normalised first and last word, and also by each part of a hyphenated first or last word. For example, "dupont-strand" is indexed under "dupont-strand", "dupont" and "strand". This finds hyphen-against-space pairs without comparing every name against every other. `_rebuild` runs once per document.

**In `Redactor`:** `_rebuild` calls the new step where `_link_short_names` runs today, before the pins are applied. The shared value of a group is chosen in this order:
1. its anchor;
2. otherwise, the name whose text needed no clean-up;
3. ties go to the most words, then the longest, then the one with accents, then the first in sorted order.

Found order must not change the grouping or the shared value.

### 2. Middle initials: `name_classify.py`

`_phrases` also yields the joined form when one or two single capitals stand between two capitalised words on one line, as in "Mireille C. Dupont". Capitals are matched with `name_classify.UPPER`, so non-ASCII initials work, and each may have a full stop or not. This is **in addition to** the phrases it yields today, so nothing found now can be lost.

The joined form is not yielded when the word before the initial is any of these:
- in `_FUNCTION`;
- on the keep-list (`rk.is_kept`);
- a common word;
- in a new document-reference set: Exhibit, Annexure, Annex, Appendix, Schedule, Section, Part, Article, Paragraph, Clause, Division, Table, Figure, Option, Class, Series.

So "Schedule C. Payment", "Exhibit B. Dupont" and "See Section A. Mireille Dupont signed." are not joined.

The model then labels the joined form like any other phrase. If it is a PERSON, the longest name is replaced first, so the initial is no longer sent.

An initial before a surname with no first name ("M. Dupont") is out of scope here.

### 3. Suggestions: new `harness/merge_suggestions.py`

`suggest(model, entities, distinct, cache, budget_s, clock, log) -> (suggestions, unchecked)`

**Input.** One item per PERSON or PARTY placeholder in the finished redaction: its value, its kind, and up to 3 sentences.
- Sentences come from the recorded spans, so they show real replacements.
- One sentence per written form, longest form first, then second sentences.
- Each is whitespace-collapsed and cut to 300 characters around the name.
- Files sent as is are not read.

**Which pairs.**
- Same kind only, and not marked "not the same" by the user.
- Each pair is put in a fixed order (sorted by normalised value) before asking, so the cache matches across preparations.
- Pairs that share a word, an initial pattern or an acronym go first. The rest follow, so nicknames and former names are still covered.

**Model calls.** Every call uses `json_mode=True` and `think=False`. `max_tokens` is 60 for question 1 and 400 for question 2, as measured: an answer cut short is unreadable. `timeout` is `min(30, remaining budget)`.

**Question 1, "same?"** Asked in both name orders, the second only if the first says "same". A suggestion needs "same" twice.

> System: You compare names found in the documents of one legal matter.
>
> Do these two names refer to the same real person or organisation? Name A: … Name B: … The lines under each name are sentences it appears in. Names may be shortened, misspelled, nicknames, initials, acronyms or former names of each other. Relatives, related companies and similarly named people are different. If the text does not settle it, answer "unsure". Return JSON only: {"answer": "same" | "different" | "unsure"}

**Question 2, the audit.** Only for pairs that passed question 1, in both orders.

> Names A and B are currently recorded as the same person or organisation. Is that record correct? [same rules] First compare what the sentences say about the role of each name, then answer. If the text does not settle it, answer "unsure". Return JSON only: {"role_a": "...", "role_b": "...", "reason": "one sentence", "answer": "correct" | "incorrect" | "unsure"}

"correct" twice gives `likely`. Anything else, including an unreadable answer, gives `check`. The roles and reason are there to make the model compare before it answers. They are discarded and never stored.

**Time limit.** The number of pairs grows with the square of the number of names. Measured speed is about 0.2 s a call.
- Checking stops after `SUGGEST_BUDGET_S = 120`, tested between calls.
- A pair stopped before both question-1 answers are in counts as `unchecked`.
- A pair that passed question 1 twice but did not finish question 2 becomes `check`.
- A progress line goes to the log every 25 pairs.

**Cache.** `matters/<id>/merge_checks.local.json`.
- Each entry is keyed by a SHA-256 digest of (model, prompt version, question, order, names, sentences). It stores only the answer word, so the file stays small.
- Preparing again asks only about new pairs. It also gets through pairs an earlier time limit left.
- Unreadable answers are not cached.
- Progress is saved even when a run stops early. Unlike `_LabelCache.save`, old entries are pruned only after a run that reached every pair.

**Failure.** Suggestions are a help, not a safeguard. Any exception ends the step, keeps what was found, counts the rest as unchecked, and never fails the preparation. The step runs after the final check and after the `MAX_PROMPT_TOKENS` check, so it can't change the redacted text or the prompt.

### 4. Storing and serving: `matters.py`, `app/server.py`

**`run_prepare`.** After the final check, it emits a stage ("Looking for names that may be the same"), runs `suggest`, and writes `merge_suggestions.local.json` into the review folder:

`{"suggestions": [{a, b, kind, status, sentence_a, sentence_b}], "unchecked": n}`

- The names are values, not placeholders.
- `sentence_a` and `sentence_b` are each name's first sentence (from its longest written form).
- The step is skipped when every file is sent as is.

**`reapply_review`** copies the file forward unchanged, with no model call.

**`live_suggestions(rev, m)`** works out what still applies, on every read:
- It resolves each stored name through the current `names.local.json` and table to (kind, canonical value, placeholder).
- It keeps a pair only if both names are still redacted, both kinds are equal and are PERSON or PARTY, and their placeholders differ.
- It drops a pair the user marked "not the same". It matches against both the resolved canonical pair and the stored raw pair.
- The `id` is a digest of the sorted, normalised resolved canonical pair. Pairs with the same id become one: `check` wins, and the first stored sentences are kept.
- Order: `likely`, then `check`, each in stored order.
- A missing file (an older review) gives no suggestions.

**`GET /api/matters/<id>/review`** gains `suggestions: [{id, status, kind, from: {name, placeholder, sentence}, into: {…}}]` and `suggestionsUnchecked`.
- `name` is the resolved canonical value.
- `into` is the matter-list entity if only one of the two is listed. Otherwise it is the name with more words, and then the longer one.

**`POST /api/matters/<id>/review/distinct`** with `{reviewId, id}` records "Not the same".
- It runs under the lock, with the same status, origin and stale-review checks as an edit.
- It stores in `distinct_names` in `matter.json` both the resolved canonical pair and every stored raw pair that collapsed into that id, so none can come back.
- It returns the remaining suggestions.
- An unknown or already dismissed id returns 200 with the current list, so repeat clicks are harmless.
- Once 500 pairs are stored, it returns 422 with "Too many names marked as not the same". Nothing is evicted.
- It doesn't change the redaction, the review id or `updated_at`.
- `distinct_names` is not part of `matter_hash`, because it can't change what is sent.

**Merging whole groups.** Today `apply_ops` "merge" moves only the named term and its listed aliases, so names linked to it automatically could come loose. It now also moves every name that `names.local.json` records under that value. It does the same for a target that was not yet listed.

**Separating.** A new op `{op: "separate", value, name}` in `apply_ops` makes two matter-list entities:
- the row's value, with every other name `names.local.json` records under it as aliases, so the rest of a group of three or more stays together;
- `name`, with its trivial variants (case, spacing, company suffix).

Two anchors are never linked, so `reapply_review` keeps them apart. If the value is already listed, `name` is removed from its aliases. A found name compatible with both is then left unlinked, which is the safe side.

**`PIPELINE_VERSION`** goes from 5 to 6, because the linking and phrase rules change what is sent. Mapped matters stay askable.

**`recover_stale`** also drops a waiting review when `rev["matter_hash"] != matter_hash(m, rev["names_model"])`, as it already does for sending. On restart, a review prepared under version 5 then moves to the same status as a missing review. It no longer opens and then fails with 409 at Edit or Approve.

### 5. The review screen: `ReviewDialog.tsx`, `lib/matters.ts`

In `IdentifierPanel`, at the top of the scrolling list:

- **Heading:** "Suggested merges (3)", with one line: "These may be the same person or company. Nothing is merged until you choose."
- **Each suggestion shows:**
  - a label, "Likely the same" or "Check this one";
  - both names with their placeholders;
  - one sentence for each name from the documents, clamped to three lines in the 320 px panel, with a "more" toggle that shows the whole sentence;
  - two buttons, "Merge" and "Not the same".

  Clicking a name searches for it, as in the rows below.
- **"Merge"** sends the existing merge edit.
- **"Not the same"** calls the new route. It writes the returned list into the `["review", matter.id, reviewId]` query with `setQueryData`, because the review id does not change.
- All buttons are disabled while an edit or this call is running.
- If `suggestionsUnchecked` is above 0: "Not every pair of names could be checked."
- Then a heading "All redacted identifiers", followed by today's list, unchanged. The filter box filters both.

Suggestions cover the whole matter, so the same ones show whichever file is open.
- The file list of a matter with several files gets one line: "3 suggested merges. Open a file to review them."
- A file too large to compare shows the suggestions without the rest of the panel.
- With no suggestions, no heading appears.
- Suggestions never block "Approve and send". There is no "accept all".

**Undoing a link.** More automatic linking needs a way back. A row's menu gains "Separate…", which lists the other written forms that share its placeholder. Choosing one sends `{op: "separate", value, name}`.

`review_file` returns `separable`, worked out from the names `names.local.json` records under that (kind, value), not from the 10 capped `surfaces` slices. It leaves out forms that differ from the value only by case, spacing, line break or company suffix, since those are always one entity.

## Tests

**Rules** (`tests/test_name_links.py`):
- Apostrophes, straight and curly.
- Hyphen against space, including "M. Dupont-Strand" against "Mireille Dupont Strand".
- Accents: "Zoë" and "Zoe" are one unit, and "Zoe" is not joined to "Zoe Strand" when "Zoë Dupont" is also present.
- "Orourke" not joined when "Jean Orourke" and "Mireille O'Rourke" are both present.
- Person titles, and "St. Clair" keeping "St".
- "Last, First"; "Mireille Dupont, Jr." not flipped.
- Initials; middle names as a subsequence ("Mireille C. Dupont" and "Mireille C. A. Dupont").
- Generation marks: "Mireille Dupont Jr." and "Mireille Dupont Sr." are separate units and never linked; "Dupont Jr." is not joined to "Mireille Dupont Sr.".
- Label words; an organisation stuck to a person.
- Digits: "Trust No 1" and "No 2"; "Larkspur Trust" not joined to "Larkspur Trust No 2".
- Numbered siblings: "Larkspur" and the two-word "Larkspur Property" both left alone beside "Larkspur Property Holdings" and "Larkspur Property Holdings 2".
- Connectors ("Dupont and Strand").
- The ambiguous "M. Strand"; "Mireille Dupont", "Mireille" and "Dupont" all in one group; relatives sharing a surname.
- Anchors:
  - two anchors never joined;
  - a found name joining a listed one;
  - found "Mireille C. Dupont" joining listed "Mireille Dupont";
  - found "Mireille C. Dupont" not joining listed "Mireille Dupont" when found "Mireille A. Dupont" is also present;
  - a longer found name not joining a shorter listed PARTY ("Acme") or a one-word listed PERSON ("Mireille");
  - a pinned short name staying apart from a later longer one.
- The same groups and shared values for any found order.
- 2,000 names in under a second.

**Phrases:**
- The joined form with one and two initials, with and without full stops, and with a non-ASCII initial.
- The parts still yielded.
- "Schedule C. Payment", "Exhibit B. Dupont" and "See Section A. Mireille Dupont" not joined.
- Redacting "Mireille C. Dupont signed." leaves no "C."

**Suggestions** (`tests/test_merge_suggestions.py`, with a fake model):
- Call options: `json_mode`, `think=False`, `max_tokens`, and a timeout bounded by the budget.
- "same" in one order only gives nothing; `likely` and `check`; unreadable answers.
- An exception midway.
- The time limit with a fake clock: stopping before question 1 ends gives unchecked; stopping during question 2 gives `check`.
- Cache hits, including with the names given in the other order; the cache kept after an early stop.
- "not the same" pairs never asked; sentences never taken from files sent as is; no role or reason stored.

**Matter flow:**
- Suggestions survive an edit without a model call.
- They vanish after a merge, "Keep as written" or a type change (including to PLACE).
- Two suggestions that collapse after a merge become one, and "Not the same" on it hides both for good.
- An unknown id; the 500-pair limit.
- A merge keeps a whole group together.
- "Not the same" survives preparing again.
- `prompt.txt` is byte-for-byte the same with and without the step.
- A failing model still gives a review; an old review without the file still opens.
- "Separate" on a group of three, then re-applying, keeps the separated form apart and the other two together.
- `separable` leaves out case and suffix variants.
- A version-5 review waiting for approval is dropped by `recover_stale`.
- The new route's status, origin and stale-review checks.

**Existing tests** pass unchanged, except one that asserts the version or the leaked initial. `test_matter_list_entity_is_not_relinked` and `test_short_name_already_emitted_keeps_its_placeholder` must pass unchanged.

**Front end:**
- The pure list logic (filtering, label text, the cache update after "Not the same") in a `.ts` file, tested with `node --test`.
- Typecheck and build.
- In a browser with an invented matter: suggestions at the top, merge, not the same, separate, several files, long sentences in the narrow panel, a narrow window, light and dark.

## Quality check with the real model

`eval/score_name_merges.py` runs the shipped code, not a copy, on invented matters in `eval/name_merges/`:
- the four invented matters used above;
- **one new matter whose names and answer key are written before the first run**.

It prints right, wrong and missed for each stage.

- The rules must make 0 wrong links in every matter. Otherwise fix or drop the rule at fault, and say so.
- On the new matter, if any wrong pair is labelled "Likely the same", the labels are not reliable enough. Report it to the owner before merging, and offer to show one neutral label for all.
- Prompts and rules are not tuned on the new matter. Report its first result, whatever it is.

## Order of work

1. `name_links.py`, the `Redactor` step (with `_link_short_names` limited to other kinds), and tests.
2. Middle initials, and tests.
3. `merge_suggestions.py`, the cache, and tests.
4. `matters.py` (including `separate`, merging whole groups and `recover_stale`), the server routes, and tests.
5. The review screen, tests, and the rebuilt `app/web/dist`.
6. The eval script and its results; one README sentence on suggested merges.
7. All test suites, and the browser check.

Merging into `main` and pushing are the owner's decision.

## Out of scope

- "Accept all", or any automatic merge by the model.
- Links between a person and a company, or to places.
- Finding names the model never reported.
- Splitting a phrase that holds two names, beyond what `_split_joined` does.
- Changing maps already made.

## Results (2026-12-26, `qwen3.5:4b`, two runs, same result)

`python eval/score_name_merges.py`, counting pairs of names. Preparing the holdout in the app exposed one rule fault (the digit of "Trust No 2" is lost, so two trusts were joined), which was fixed; the scores below were the same before and after that fix, but the holdout is no longer fully unseen.

| | Real pairs | Rules right / wrong | "Likely" right / wrong | "Check" right / wrong | Joined if every suggestion is judged correctly |
|---|---|---|---|---|---|
| Four earlier invented matters | 52 | 10 / 0 | 16 / 0 | 5 / 2 | 39 |
| Holdout (`clinic`) | 26 | 4 / 0 | 4 / 0 | 9 / 3 | 24 |

"Likely" and "check" count suggestions; one suggestion can join several pairs.
