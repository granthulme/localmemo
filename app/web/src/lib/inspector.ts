// The inspector's address and its account of what a matter's map sent. Zero imports, so node --test can run it
// directly (app/web/tests/inspector.test.mjs).

/** The address `tab` for an inspector view. Null on a local chat's Details, which has no reader. */
export function inspectorTab(
  view: "overview" | "memo" | "egress",
  activeReader: string | null
): string | null {
  if (view === "memo") return "memo";
  if (view === "egress") return "sent";
  return activeReader ? `reader:${activeReader}` : null;
}

/** What Savant was last sent for a chat's client matter. Only the latest map is recorded. */
export function formatMatterEgress(
  egress: { outbound_chars: number | null; mapped_at: string | null },
  options: { timeZone?: string } = {}
): string {
  const chat = "This chat and its follow-ups sent 0 chars.";
  const chars = egress.outbound_chars != null ? `${egress.outbound_chars.toLocaleString("en-US")} chars` : "";
  const date = egress.mapped_at
    ? new Date(egress.mapped_at).toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
        year: "numeric",
        timeZone: options.timeZone,
      })
    : "";
  if (!chars && !date) return `This matter was mapped by Savant after your approval. ${chat}`;
  return `Latest approved send to Savant for this matter${chars ? `: ${chars}` : ""}${date ? ` on ${date}` : ""}. ${chat}`;
}
