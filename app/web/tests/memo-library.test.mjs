// Run (Node >= 22.18):  node --test app/web/tests/memo-library.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, "../src/lib", name)).href);
const {
  chatTitle,
  displayChatTitle,
  exportBaseName,
  exportUrl,
  followupExtraQuestion,
  isUserChat,
  memoDate,
  splitFollowupSection,
  stripLeadingH1,
} = await load("memoLibrary.ts");
const { plainLinks } = await load("copyText.ts");

test("displayChatTitle: a given title, else the cleaned question", () => {
  const question = "I am the CFO of Acme.  Is the\nnotice late?";
  assert.equal(displayChatTitle({ title: "  Notice — Acme ", question }), "Notice — Acme");
  assert.equal(displayChatTitle({ title: "   ", question }), "Is the notice late?");
  assert.equal(displayChatTitle({ question }), chatTitle(question));
});

test("isUserChat: chats, not recorded evaluation runs", () => {
  assert.equal(isUserChat({ run: "20261226T061315Z-chat" }), true);
  assert.equal(isUserChat({ run: "x", kind: "chat" }), true);
  assert.equal(isUserChat({ run: "20261214T053422Z-memo-dialogue", kind: "evaluation" }), false);
});

test("exportUrl: the privacy record only when asked for", () => {
  const item = { run: "20261226T061315Z-chat", model: "qwen3.5_4b", id: "live-a b" };
  const base = "/api/item/20261226T061315Z-chat/qwen3.5_4b/live-a%20b/export";
  assert.equal(exportUrl(item, "docx"), `${base}?format=docx`);
  assert.equal(exportUrl(item, "md", false), `${base}?format=md`);
  assert.equal(exportUrl(item, "docx", true), `${base}?format=docx&privacy=1`);
});

test("exportBaseName: same rules as export_memo.export_filename", () => {
  assert.equal(
    exportBaseName("Sustainability reporting", "20261226T061315Z-chat"),
    "localmemo-sustainability-reporting-2026-12-26"
  );
  assert.equal(exportBaseName("Résumé: “§ 206.5”?", "x"), "localmemo-resume-206-5");
  assert.equal(exportBaseName("§§ — ", "20261226T061315Z-chat"), "localmemo-research-memo-2026-12-26");
  assert.equal(exportBaseName("a".repeat(55) + " bcd", "x"), `localmemo-${"a".repeat(55)}`);
});

test("memoDate: the UTC day it was created, else the run's", () => {
  assert.equal(memoDate({ run: "x", created: "2026-12-26T23:30:00-02:00" }), "27 December 2026");
  assert.equal(memoDate({ run: "20261206T061315Z-chat", created: null }), "6 December 2026");
  assert.equal(memoDate({ run: "x" }), "");
});

test("stripLeadingH1: only the memo's own title", () => {
  assert.equal(stripLeadingH1("# Research memo — Act\n\n\n## Governing\n"), "## Governing\n");
  assert.equal(stripLeadingH1("## Governing\n\n# Later\n"), "## Governing\n\n# Later\n");
  assert.equal(stripLeadingH1("# Only a title"), "");
});

test("splitFollowupSection: heading and body", () => {
  assert.deepEqual(splitFollowupSection("## Follow-up 1: *x* <v2>\n\n> \"q\"\n"), {
    heading: "Follow-up 1: *x* <v2>",
    body: "> \"q\"\n",
  });
  assert.deepEqual(splitFollowupSection("no heading\n"), { heading: "", body: "no heading\n" });
});

test("followupExtraQuestion: only what the heading cuts off", () => {
  assert.equal(followupExtraQuestion({ message: " s 1707B " }), null);
  assert.equal(followupExtraQuestion({ message: "x".repeat(120) }), null);
  assert.equal(followupExtraQuestion({ message: "x".repeat(121) }), "x".repeat(121));
  assert.equal(followupExtraQuestion({ message: "one\n# two" }), "one\n# two");
});

test("plainLinks: escapes are kept for text that is parsed again", () => {
  const md = "[Draft\\_\\<v2\\>\\_\\*final\\*.pdf, line 4](#src=D1%3A2&lines=4-4) [**A \\| B**](#provision=1)";
  assert.equal(plainLinks(md, { keepEscapes: true }), "Draft\\_\\<v2\\>\\_\\*final\\*.pdf, line 4 **A \\| B**");
  assert.equal(plainLinks(md), "Draft_<v2>_*final*.pdf, line 4 **A \\| B**");
});
