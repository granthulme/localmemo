// Run (Node >= 22.18):  node --test app/web/tests/recents.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const { shortRunDate, dedupeRecentItems, makeDocNameResolver, pickPendingQuestionsMatter } = await import(
  pathToFileURL(path.join(here, "../src/lib/recents.ts")).href
);

test("shortRunDate: month, day, separator and 24-hour time", () => {
  assert.equal(shortRunDate("20261226T061315Z-chat", "UTC"), "Dec 26 · 06:13");
  assert.equal(shortRunDate("20261226T181315Z-chat", "UTC"), "Dec 26 · 18:13");
});

test("shortRunDate: midnight is 00, never 24", () => {
  assert.equal(shortRunDate("20261226T000500Z-chat", "UTC"), "Dec 26 · 00:05");
});

test("shortRunDate: a UTC time crosses midnight in another time zone", () => {
  assert.equal(shortRunDate("20261226T233000Z-chat", "Australia/Sydney"), "Dec 27 · 10:30");
  assert.equal(shortRunDate("20261226T061315Z-chat", "America/Los_Angeles"), "Dec 25 · 22:13");
});

test("shortRunDate: anything else comes back as is", () => {
  assert.equal(shortRunDate("demo", "UTC"), "demo");
  assert.equal(shortRunDate("", "UTC"), "");
});

test("dedupeRecentItems: keeps order and the first of each question", () => {
  const items = [
    { run: "3", doc: "far", question: "Is  it due?" },
    { run: "2", doc: "far", question: " is it\ndue? " },
    { run: "1", doc: "far", question: "Another" },
  ];
  assert.deepEqual(dedupeRecentItems(items, 3).map((i) => i.run), ["3", "1"]);
});

test("dedupeRecentItems: the same question over another document is kept", () => {
  const items = [
    { doc: "far", question: "Q" },
    { doc: "matter:m-1", question: "Q" },
  ];
  assert.equal(dedupeRecentItems(items, 3).length, 2);
});

test("dedupeRecentItems: limit", () => {
  const items = ["a", "b", "c", "d"].map((question) => ({ doc: "far", question }));
  assert.deepEqual(dedupeRecentItems(items, 3).map((i) => i.question), ["a", "b", "c"]);
  assert.deepEqual(dedupeRecentItems(items, 0), []);
});

test("makeDocNameResolver: matters, deleted matters and public documents", () => {
  const name = makeDocNameResolver(
    [
      { id: "m-1", name: "Active matter" },
      { id: "m-2", name: "Archived matter", archived: true },
      { id: "pub-far", name: "Federal Acquisition Regulation", docId: "far" },
    ],
    { far: "FAR short", caa2021: "US Appropriations Act 2021" }
  );
  assert.equal(name("matter:m-1"), "Active matter");
  assert.equal(name("matter:m-2"), "Archived matter");
  assert.equal(name("matter:gone"), "Client matter");
  assert.equal(name("far"), "Federal Acquisition Regulation");
  assert.equal(name("caa2021"), "US Appropriations Act 2021");
  assert.equal(name("other"), "other");
  assert.equal(name(undefined), "Document");
  assert.equal(name(""), "Document");
});

const matter = (over = {}) => ({ id: "m", kind: "client_matter", mapStatus: "mapped", questions: [{}], ...over });

test("pickPendingQuestionsMatter: a chosen matter is the only candidate", () => {
  const other = matter({ id: "other" });
  const chosen = matter({ id: "chosen" });
  assert.equal(pickPendingQuestionsMatter(chosen, [other, chosen]), chosen);
  assert.equal(pickPendingQuestionsMatter(matter({ questions: [] }), [other]), null);
  assert.equal(pickPendingQuestionsMatter(matter({ kind: "public_authority" }), [other]), null);
});

test("pickPendingQuestionsMatter: nothing chosen picks the first eligible", () => {
  const first = matter({ id: "first", mapStatus: "needs_remap" });
  const skipped = [
    matter({ mapStatus: "mapping" }),
    matter({ mapStatus: "sending" }),
    matter({ archived: true }),
    matter({ questions: undefined }),
  ];
  assert.equal(pickPendingQuestionsMatter(null, [...skipped, first, matter()]), first);
  assert.equal(pickPendingQuestionsMatter(null, skipped), null);
});
