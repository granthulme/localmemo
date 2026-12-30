import type { ActiveJob, JobSnapshot } from "./activeJobs";
import type { Scope } from "./hash-route";
import type {
  AskJobPayload,
  DemoAnswers,
  DocId,
  DocumentWindow,
  EnvironmentInfo,
  ItemDetail,
  LocalSettings,
  ReaderId,
  RunGroup,
  SearchHit,
  ServerSettings,
  SourceText,
  UsageSummary,
} from "./types";

export const DOC_SHORT_NAMES: Record<string, string> = {
  caa2021: "US Appropriations Act 2021",
  corporations_act: "Corporations Act (Aus)",
  far: "Federal Acquisition Reg.",
};

export const DOC_BADGE_LABELS: Record<string, string> = {
  caa2021: "CAA 2021",
  corporations_act: "Corps Act",
  far: "FAR",
};

export const READER_NAMES: Record<string, string> = {
  sonnet: "Claude Sonnet",
  savant: "Savant",
  opus: "Claude Opus",
};

export function docShortName(doc: DocId | undefined): string {
  if (!doc) return "Document";
  return DOC_SHORT_NAMES[doc] ?? doc;
}

/** True for a chat over a client matter (doc handle "matter:<id>"). */
export function isMatterDoc(doc: DocId | undefined): boolean {
  return typeof doc === "string" && doc.startsWith("matter:");
}

/** The name to show for an item's document: a client matter's own name, else the short name. */
export function itemDocName(item: { doc: DocId; doc_title?: string }): string {
  return isMatterDoc(item.doc) ? item.doc_title || "Client matter" : docShortName(item.doc);
}

export function docBadgeLabel(doc: DocId | undefined): string {
  if (!doc) return "Doc";
  return DOC_BADGE_LABELS[doc] ?? doc;
}

export function readerName(reader: ReaderId): string {
  return READER_NAMES[reader] ?? reader;
}

export function formatNumber(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return "—";
  return Number(n).toLocaleString();
}

export function formatModelName(model: string): string {
  return model.replace("_", ":");
}

export function formatRunStamp(run: string): string {
  const m = run.match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})/);
  if (!m) return run;
  return `${m[3]}/${m[2]} ${m[4]}:${m[5]} UTC`;
}

export function formatDuration(seconds: number | undefined): string {
  if (seconds == null) return "—";
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded}s`;
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return `${mins}m ${secs}s`;
}

/** A refused request: `error` is the server's own word for it, `data` its whole JSON answer. */
export class RequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly error?: string,
    readonly data?: Record<string, unknown>
  ) {
    super(message);
  }

  /** A deleted chat is off the list although some of its files remain (see deleteChat). */
  get removedFromList(): boolean {
    return this.data?.removedFromList === true;
  }
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let message = res.statusText;
    let error: string | undefined;
    let data: Record<string, unknown> | undefined;
    try {
      data = (await res.json()) as Record<string, unknown>;
      error = data.error as string | undefined;
      if (error) message = error;
    } catch {
      // ignore non-json error body
    }
    throw new RequestError(message || `Request failed (${res.status})`, res.status, error, data);
  }
  return res.json() as Promise<T>;
}

/** Workspace routes live under /api, demo routes (read-only) under /api/demo. */
function base(scope: Scope): string {
  return scope === "demo" ? "/api/demo" : "/api";
}

export function fetchRuns(scope: Scope = "workspace"): Promise<RunGroup[]> {
  return fetchJson<RunGroup[]>(`${base(scope)}/runs`);
}

export function fetchDemoAnswers(): Promise<DemoAnswers> {
  return fetchJson<DemoAnswers>("/api/demo/answers");
}

export function fetchEnv(): Promise<EnvironmentInfo> {
  return fetchJson<EnvironmentInfo>("/api/env");
}

export function fetchItem(
  run: string,
  model: string,
  id: string,
  scope: Scope = "workspace"
): Promise<ItemDetail> {
  return fetchJson<ItemDetail>(
    `${base(scope)}/item/${encodeURIComponent(run)}/${encodeURIComponent(model)}/${encodeURIComponent(id)}`
  );
}

export function fetchSource(
  doc: DocId,
  key: string,
  scope: Scope = "workspace"
): Promise<SourceText> {
  return fetchJson<SourceText>(
    `${base(scope)}/source/${encodeURIComponent(doc)}/${encodeURIComponent(key)}`
  );
}

/** Lines of the file a section is in. Without `from`, a window that opens just before the section. */
export function fetchDocument(doc: DocId, key: string, from?: number, count?: number): Promise<DocumentWindow> {
  const query = new URLSearchParams();
  if (from !== undefined) query.set("from", String(from));
  if (count !== undefined) query.set("count", String(count));
  return fetchJson<DocumentWindow>(
    `/api/document/${encodeURIComponent(doc)}/${encodeURIComponent(key)}${query.size ? `?${query}` : ""}`
  );
}

async function postJson<T>(url: string, body: unknown, method = "POST"): Promise<T> {
  return fetchJson<T>(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
}

/** The settings kept on the server. Workspace only: there is no demo route. */
export function fetchSettings(): Promise<ServerSettings> {
  return fetchJson<ServerSettings>("/api/settings");
}

export function patchSettings(patch: Partial<LocalSettings>): Promise<ServerSettings> {
  return postJson<ServerSettings>("/api/settings", patch, "PATCH");
}

/** What Savant calls cost. `month` is "YYYY-MM"; without it, the present month (UTC). */
export function fetchUsage(month?: string): Promise<UsageSummary> {
  return fetchJson<UsageSummary>(`/api/usage${month ? `?month=${encodeURIComponent(month)}` : ""}`);
}

/** Ask the local model a follow-up in one of your chats. */
export function startFollowUp(
  run: string,
  model: string,
  id: string,
  message: string
): Promise<{ job: string }> {
  return postJson<{ job: string }>(
    `/api/chat/${encodeURIComponent(run)}/${encodeURIComponent(model)}/${encodeURIComponent(id)}/followup`,
    { message }
  );
}

function chatUrl(run: string, model: string, id: string): string {
  return `/api/chat/${encodeURIComponent(run)}/${encodeURIComponent(model)}/${encodeURIComponent(id)}`;
}

/** Give a chat its own title; "" goes back to the one made from its question. */
export function renameChat(
  run: string,
  model: string,
  id: string,
  title: string
): Promise<{ run: string; model: string; id: string; title: string | null }> {
  return postJson(chatUrl(run, model, id), { title }, "PATCH");
}

/** Delete a chat from this machine. A RequestError with `removedFromList` means it is gone from the list, but
 * some files wait to be deleted. */
export function deleteChat(
  run: string,
  model: string,
  id: string
): Promise<{ deleted: { run: string; model: string; id: string } }> {
  return fetchJson(chatUrl(run, model, id), { method: "DELETE" });
}

/** Search saved memos by title, question, matter, words or cited provision. */
export function searchMemos(query: string): Promise<{ query: string; results: SearchHit[] }> {
  return fetchJson(`/api/search?q=${encodeURIComponent(query)}`);
}

/** Download a local model through Ollama (qwen3.5:4b or qwen3.5:9b). */
export function startPull(model: string): Promise<{ job: string }> {
  return postJson<{ job: string }>("/api/setup/pull", { model });
}

export function saveSavantKey(key: string): Promise<{ savant: boolean }> {
  return postJson<{ savant: boolean }>("/api/setup/key", { key });
}

export function removeSavantKey(): Promise<{ savant: boolean }> {
  return fetchJson<{ savant: boolean }>("/api/setup/key", { method: "DELETE" });
}

/** The research questions and follow-ups running now, newest first. */
export function fetchActiveJobs(): Promise<{ jobs: ActiveJob[] }> {
  return fetchJson<{ jobs: ActiveJob[] }>("/api/jobs/active");
}

export function fetchJob(id: string, init?: { signal?: AbortSignal }): Promise<JobSnapshot> {
  return fetchJson<JobSnapshot>(`/api/jobs/${encodeURIComponent(id)}`, init);
}

/** `status` is "cancelling", or how the job had already ended. */
export function cancelJob(id: string): Promise<{ id: string; status: string }> {
  return postJson<{ id: string; status: string }>(`/api/jobs/${encodeURIComponent(id)}/cancel`, {});
}

export function startAskJob(payload: AskJobPayload): Promise<{ job: string }> {
  return fetchJson<{ job: string }>("/api/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
