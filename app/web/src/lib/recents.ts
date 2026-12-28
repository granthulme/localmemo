// Recent research: dates, names and which items to show. Zero imports, so node --test can run it directly
// (app/web/tests/recents.test.mjs).

/** "20261226T061315Z-chat" -> "Dec 26 · 06:13" in the browser's time zone (or `timeZone`). */
export function shortRunDate(run: string, timeZone?: string): string {
  const m = run.match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z/);
  if (!m) return run;
  const [y, mo, d, h, mi, s] = m.slice(1).map(Number);
  const date = new Date(Date.UTC(y, mo - 1, d, h, mi, s));
  const parts = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).formatToParts(date);
  const part = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${part("month")} ${part("day")} · ${part("hour")}:${part("minute")}`;
}

/** The first `limit` items, leaving out a question already listed for the same document. */
export function dedupeRecentItems<T extends { doc: string; question: string }>(items: T[], limit: number): T[] {
  const seen = new Set<string>();
  const out: T[] = [];
  for (const it of items) {
    if (out.length >= limit) break;
    const key = `${it.doc}\n${it.question.toLowerCase().replace(/\s+/g, " ").trim()}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(it);
  }
  return out;
}

/** Names an item's document: the matter's own name, else the public document's short name. */
export function makeDocNameResolver(
  matters: ReadonlyArray<{ id: string; name: string; docId?: string }>,
  shortNames: Record<string, string>
): (doc: string | undefined) => string {
  const names = new Map(matters.map((m) => [m.docId ?? `matter:${m.id}`, m.name]));
  return (doc) => {
    if (!doc) return "Document";
    const name = names.get(doc);
    if (name) return name;
    // A deleted matter: its chats remain, but its name is gone.
    if (doc.startsWith("matter:")) return "Client matter";
    return shortNames[doc] ?? doc;
  };
}

/** The one matter to nudge about Savant's questions. A chosen matter is the only candidate, so another
 * client's name never shows while composing against it. */
export function pickPendingQuestionsMatter<
  T extends { kind: string; archived?: boolean; mapStatus: string; questions?: unknown[] },
>(selectedMatter: T | null, clientMatters: ReadonlyArray<T>): T | null {
  const eligible = (m: T) =>
    m.kind === "client_matter" &&
    !m.archived &&
    m.mapStatus !== "mapping" &&
    m.mapStatus !== "sending" &&
    (m.questions?.length ?? 0) > 0;
  if (selectedMatter) return eligible(selectedMatter) ? selectedMatter : null;
  return clientMatters.find(eligible) ?? null;
}
