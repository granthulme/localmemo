export type DocId = "caa2021" | "corporations_act" | "far" | (string & {});
export type ReaderId = "sonnet" | "savant" | "opus" | (string & {});
export type QuestionSet = "live" | "fresh" | "original" | (string & {});

export interface RunItemSummary {
  run: string;
  model: string;
  id: string;
  doc: DocId;
  question: string;
  set: QuestionSet;
  readers: ReaderId[];
  /** The title you gave a chat; for a demo item, the worked example's title. */
  title?: string;
  /** Demo items only: a one-line summary. */
  summary?: string;
  /** Demo items only, filled in by the client: each reader's grade. */
  grades?: { label: string; grade: "pass" | "partial" | "fail" | null }[];
}

export interface RunGroup {
  run: string;
  items: RunItemSummary[];
}

/** Plain text around a search match. Never HTML. */
export interface SearchSnippet {
  before: string;
  match: string;
  after: string;
}

/** A saved memo that matches a search (/api/search), best first. */
export interface SearchHit {
  run: string;
  model: string;
  id: string;
  doc: DocId;
  doc_title: string;
  title: string | null;
  question: string;
  kind: "chat" | "evaluation";
  readers: ReaderId[];
  match_in: "citation" | "title" | "question" | "doc" | "memo";
  snippet: SearchSnippet;
}

export interface ResolvedRequest {
  request: string;
  resolved?: string[];
  searched?: string[];
}

export interface ReaderRound {
  round: number;
  prompt_chars?: number;
  requests: string[];
  resolved: ResolvedRequest[];
  reply: string;
}

export interface ReaderDetail {
  markdown: string;
  rounds: ReaderRound[];
}

export interface BuildStats {
  listing?: boolean;
  seconds?: number;
  calls?: number;
  sections_read?: number;
  timed_out?: boolean;
}

export interface UnitStats {
  units?: number;
  relevant?: number;
  sections?: number;
}

/** One follow-up in a chat: what the user asked and the memo section the local pipeline added. */
export interface FollowUp {
  n: number;
  message: string;
  kind: "fetch" | "research" | "documents";
  requests: string[];
  section_md: string;
  /** The map this follow-up's line numbers belong to (client matters). */
  map_hash?: string;
  created: string;
  chars_sent: number;
}

export interface ItemDetail {
  run: string;
  model: string;
  id: string;
  question: string;
  /** The title you gave this chat, if any. */
  title?: string;
  created?: string | null;
  /** The notes at the end of every export, worded by the server (workspace items only). */
  export_footer?: { verification_note: string; source_summary: string; privacy_record: string };
  doc: DocId;
  doc_title?: string;
  doc_chars: number | null;
  /** "chat": your own local chat. "evaluation": a recorded run with AI-reader rounds (read-only). */
  kind?: "chat" | "evaluation";
  /** The first memo, without follow-ups. */
  memo: string;
  /** memo.md with every follow-up appended (what "Copy question + memo" copies). */
  memo_full?: string;
  build: BuildStats;
  units: UnitStats;
  /** Recorded evaluation readers only. Never present for a chat. */
  readers: Record<string, ReaderDetail>;
  followups?: FollowUp[];
  /** A follow-up job still running for this chat (reconnect to its events). */
  active_job?: string | null;
  /** Characters that left this computer for this item: 0 for a chat. */
  sent_total?: number;
  followup_hint?: string;
  /** A chat over a client matter: the one approved redacted map that was sent to Savant. Fields are
   * null when not recorded (chats from before this was kept). */
  egress?: { kind: "matter"; outbound_chars: number | null; mapped_at: string | null };
  /** The map the first memo's line numbers belong to (client matters). */
  map_hash?: string;
}

/** Lines of one file, numbered from 1 in that file. */
export interface DocumentWindow {
  key: string;
  title: string;
  section_label: string;
  first: number;
  last: number;
  total: number;
  section: [number, number];
  map_hash: string | null;
  lines: string[];
}

/** Opens a citation: its section, the cited lines, the map the memo was written from, and where the quote starts
 * in the first line and ends in the last. */
export type OpenSource = (key: string, lines?: [number, number], mapHash?: string, cols?: [number, number]) => void;

export interface SourceText {
  key: string;
  label: string;
  where: string;
  text: string;
  truncated: boolean;
}

export interface EnvDoc {
  id: DocId;
  title: string;
}

export interface Recommendation {
  model: string | null;
  reason: string;
  accelerator: string;
  memory_gb: number | null;
}

export interface LocalSettings {
  /** "" means "use the server's default" (the model install.py chose, or the hardware recommendation). */
  localModel: string;
  /** Tokens, for local research and follow-ups. */
  contextWindow: number;
  /** 0 means no cap. */
  monthlyBudgetUsd: number;
  budgetEnforcement: "warn" | "block";
}

/** GET and PATCH /api/settings. `persisted` is false until something has been saved. */
export interface ServerSettings extends LocalSettings {
  persisted: boolean;
}

/** One Savant call, as the ledger keeps it, with the names to show. */
export interface UsageEntry {
  ts: string;
  kind: "client" | "public";
  operation: string;
  target_id: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  outbound_chars: number;
  estimated_cost_usd: number;
  /** The reply reported no usage: tokens were estimated from the text's length. */
  estimated_tokens_only: boolean;
  targetName: string;
  operationLabel: string;
}

export interface UsageMatterBreakdown {
  kind: "client" | "public";
  targetId: string;
  name: string;
  costUsd: number;
  calls: number;
  inputTokens: number;
  outputTokens: number;
}

/** GET /api/usage: `mtd` and `byMatter` are for `month` (UTC), `entries` are the latest calls of any month. */
export interface UsageSummary {
  month: string;
  mtd: {
    totalUsd: number;
    publicUsd: number;
    publicCount: number;
    clientUsd: number;
    clientCount: number;
    inputTokens: number;
    outputTokens: number;
    cachedTokens: number;
    reasoningTokens: number;
    calls: number;
  };
  allTime: { totalUsd: number; calls: number };
  byMatter: UsageMatterBreakdown[];
  entries: UsageEntry[];
  rates: { inputPerMillion: number; outputPerMillion: number; cachedInputPerMillion: number };
}

/** Numbered lines of a case file's extracted text. `matches` is present when a search was asked for. */
export interface FileTextWindow {
  fileId: string;
  name: string;
  category: string;
  ext: string;
  chars: number;
  total: number;
  first: number;
  last: number;
  lines: string[];
  extractWarnings: string[];
  /** The original can be opened in the browser (PDFs and images). */
  hasRaw: boolean;
  matches?: { line: number; text: string }[];
  matchesTotal?: number;
}

export interface EnvironmentInfo {
  /** The model the server uses when none is picked in Settings. */
  default_model: string;
  /** The context window local research and follow-ups use now. Missing: the server is older than this page. */
  context_window?: number;
  recommendation: Recommendation;
  model_sizes_gb: Record<string, number>;
  ollama: "running" | "not_running";
  local_models: string[];
  documents: { ready: boolean; missing: string[] };
  /** A SubQ Savant API key is saved (only needed to map client matters). Never the key itself. */
  savant: boolean;
  /** A model download still running (reconnect to its events). */
  active_pull_job: string | null;
  /** An OCR install still running (reconnect to its events). */
  active_ocr_job?: string | null;
  docs: EnvDoc[];
  /** True when the committed demo bundle is present and valid. */
  demo_available?: boolean;
  /** LocalMemo's code changed after this server started. Missing: the server is older than this page. */
  restart_needed?: boolean;
}

export interface AskJobPayload {
  doc: DocId;
  question: string;
  /** Left out to use the server's default model. */
  model?: string;
}

export interface JobEvent {
  t: number;
  kind: "stage" | "log" | "egress" | "done" | "error" | "cancelled" | "followup" | "progress";
  stage?: string;
  route?: "fetch" | "research" | "documents";
  reader?: string;
  chars?: number;
  text?: string;
  run?: string;
  model?: string;
  id?: string;
  entry?: FollowUp;
  status?: string;
  total?: number;
  completed?: number;
  /** OCR install: the packages are in, but LocalMemo must restart to load them. */
  restartRequired?: boolean;
}

/** Demo: what each reader finally said about one question, with its grade. */
export interface DemoReaderAnswer {
  label: string;
  grade: "pass" | "partial" | "fail" | null;
  answer: string;
}

export interface DemoQuestion {
  id: string;
  doc: DocId;
  title: string;
  question: string;
  answer_key: string;
  readers: Record<string, DemoReaderAnswer>;
}

export interface DemoAnswers {
  questions: DemoQuestion[];
}
