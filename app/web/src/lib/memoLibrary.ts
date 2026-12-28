// Saved chats: their titles, export addresses and the text of the print view. Zero imports, so node --test can
// run it directly (app/web/tests/memo-library.test.mjs). The text helpers mirror harness/export_memo.py: keep
// the two in step.

/** The longest title a chat can be given (chat.MAX_TITLE_CHARS). */
export const MAX_TITLE_CHARS = 160;

/** Shorten long legal questions into clean single-line chat titles */
export function chatTitle(question: string): string {
  const cleaned = question
    .replace(/^I am (?:the )?[^.?!]+?[.?!]\s+/i, "")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned || question.trim();
}

/** The title a chat was given, else one made from its question. */
export function displayChatTitle(item: { title?: string | null; question: string }): string {
  return item.title?.trim() || chatTitle(item.question);
}

/** Your own chats can be renamed and deleted; recorded evaluation runs are read-only. */
export function isUserChat(item: { run: string; kind?: string }): boolean {
  return item.kind === "chat" || item.run.endsWith("-chat");
}

export function exportUrl(
  item: { run: string; model: string; id: string },
  format: "docx" | "md",
  includePrivacy = false
): string {
  const path = [item.run, item.model, item.id].map(encodeURIComponent).join("/");
  return `/api/item/${path}/export?format=${format}${includePrivacy ? "&privacy=1" : ""}`;
}

/** An exported file's name without its extension: the PDF name the browser suggests. */
export function exportBaseName(titleOrQuestion: string, run: string): string {
  const slug =
    titleOrQuestion
      .normalize("NFKD")
      .replace(/[^\x00-\x7f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 56)
      .replace(/-+$/, "") || "research-memo";
  const day = run.match(/^(\d{4})(\d{2})(\d{2})T/);
  return `localmemo-${slug}${day ? `-${day[1]}-${day[2]}-${day[3]}` : ""}`;
}

const MONTHS = [
  "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
  "December",
];

/** The memo's UTC date, "26 December 2026"; "" when none is recorded. */
export function memoDate(item: { run: string; created?: string | null }): string {
  const created = item.created ? new Date(item.created) : null;
  if (created && !Number.isNaN(created.getTime())) {
    return `${created.getUTCDate()} ${MONTHS[created.getUTCMonth()]} ${created.getUTCFullYear()}`;
  }
  const m = item.run.match(/^(\d{4})(\d{2})(\d{2})T/);
  const month = m ? MONTHS[Number(m[2]) - 1] : undefined;
  return m && month ? `${Number(m[3])} ${month} ${m[1]}` : "";
}

/** The memo without its own "# Research memo ..." title. */
export function stripLeadingH1(md: string): string {
  return md.replace(/^\s*# [^\n]*(?:\n[ \t]*)*(?:\n|$)/, "");
}

/** A follow-up's heading (it holds the user's words, so it is shown as plain text) and its answer. */
export function splitFollowupSection(sectionMd: string): { heading: string; body: string } {
  if (!sectionMd.startsWith("## ")) return { heading: "", body: sectionMd };
  const end = sectionMd.indexOf("\n");
  if (end < 0) return { heading: sectionMd.slice(3).trim(), body: "" };
  return { heading: sectionMd.slice(3, end).trim(), body: sectionMd.slice(end + 1).replace(/^\n+/, "") };
}

/** The whole message, when the follow-up's heading shows only a part of it (its first line, up to 120). */
export function followupExtraQuestion(entry: { message: string }): string | null {
  const message = entry.message.trim();
  const firstLine = [...message.split(/\r\n|\r|\n/)[0]].slice(0, 120).join("");
  return message === firstLine ? null : message;
}
