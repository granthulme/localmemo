// Run (Node >= 22.18):  node --test app/web/tests/active-jobs.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const lib = (name) => import(pathToFileURL(path.join(here, `../src/lib/${name}.ts`)).href);
const {
  activeAskJobs, activeFollowupJobs, busyJobOf, chatKey, endedJobsNeedingNotice, eventElapsedSec, formatElapsed,
  isViewingJob, jobStatusLabel, jobTargetHash,
} = await lib("activeJobs");
const { parseHash } = await lib("hash-route");

const CHAT = { run: "20261228T010203Z-chat", model: "qwen3.5_4b", id: "live-abc" };
const ask = { id: "a1", kind: "ask", status: "running", created_at: 100, meta: { doc: "far", question: "Q?" } };
const followup = { id: "f1", kind: "followup", status: "running", created_at: 200, meta: { ...CHAT, message: "M" } };
const elsewhere = { activeView: "ask", jobId: null, item: null };
const onJob = { activeView: "job", jobId: "a1", item: null };
const onChat = { activeView: "replay", jobId: null, item: CHAT };

test("jobs by kind, and a chat's key", () => {
  assert.deepEqual(activeAskJobs([ask, followup]), [ask]);
  assert.deepEqual(activeFollowupJobs([ask, followup]), [followup]);
  assert.equal(chatKey(CHAT.run, CHAT.model, CHAT.id), "20261228T010203Z-chat/qwen3.5_4b/live-abc");
});

test("isViewingJob: an ask on its own page, a follow-up in its chat", () => {
  assert.equal(isViewingJob(ask, onJob), true);
  assert.equal(isViewingJob(ask, { ...onJob, jobId: "other" }), false);
  assert.equal(isViewingJob(ask, { ...onJob, activeView: "matter" }), false);
  assert.equal(isViewingJob(followup, onChat), true);
  assert.equal(isViewingJob(followup, { ...onChat, item: { ...CHAT, id: "live-other" } }), false);
  assert.equal(isViewingJob(followup, { ...onChat, activeView: "matter" }), false);
  assert.equal(isViewingJob(followup, elsewhere), false);
});

test("jobTargetHash: for a listed job and for a 409's payload", () => {
  assert.equal(jobTargetHash(ask), "#job=a1");
  assert.deepEqual(parseHash(jobTargetHash(followup)).item, CHAT);
  const busy = busyJobOf(409, { error: "busy", job: "f1", kind: "followup", meta: followup.meta });
  assert.equal(jobTargetHash(busy), jobTargetHash(followup));
  assert.equal(jobTargetHash(busyJobOf(409, { job: "a1", kind: "ask", meta: ask.meta })), "#job=a1");
  assert.equal(jobTargetHash(busyJobOf(409, { job: "a1", kind: null })), "#job=a1");
});

test("busyJobOf: only a 409 that names a job", () => {
  assert.equal(busyJobOf(409, { error: "Files changed since the map: map again." }), null);
  assert.equal(busyJobOf(400, { job: "a1" }), null);
  assert.equal(busyJobOf(409, undefined), null);
});

test("elapsed times", () => {
  assert.equal(formatElapsed(100, 142_900), "0:42");
  assert.equal(formatElapsed(100, 418_000), "5:18");
  assert.equal(formatElapsed(100, 99_000), "0:00");
  assert.equal(eventElapsedSec(105.4, 100), 5);
  assert.equal(eventElapsedSec(99, 100), 0);
});

test("jobStatusLabel", () => {
  assert.equal(jobStatusLabel(ask), "Running");
  assert.equal(jobStatusLabel(followup), "Follow-up");
  assert.equal(jobStatusLabel({ ...followup, status: "cancelling" }), "Cancelling…");
});

test("endedJobsNeedingNotice: endings nobody saw", () => {
  assert.deepEqual(endedJobsNeedingNotice([ask, followup], [], new Set(), elsewhere), [ask, followup]);
  assert.deepEqual(endedJobsNeedingNotice([ask], [ask], new Set(), elsewhere), []);
  assert.deepEqual(endedJobsNeedingNotice([], [ask], new Set(), elsewhere), []);
});

test("endedJobsNeedingNotice: the job's own open view shows its ending", () => {
  assert.deepEqual(endedJobsNeedingNotice([ask], [], new Set(), onJob), []);
  assert.deepEqual(endedJobsNeedingNotice([followup], [], new Set(), onChat), []);
});

test("endedJobsNeedingNotice: an ending already shown is not repeated after leaving its view", () => {
  // Completed: the view marked it handled and moved to the memo before the list was refreshed.
  const memo = { activeView: "replay", jobId: null, item: { ...CHAT, id: "live-a1" } };
  assert.deepEqual(endedJobsNeedingNotice([ask], [], new Set(["a1"]), memo), []);
  // Failed: the user saw the error, then went elsewhere.
  assert.deepEqual(endedJobsNeedingNotice([ask], [], new Set(["a1"]), elsewhere), []);
});
